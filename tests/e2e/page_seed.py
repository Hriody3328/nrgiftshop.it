"""Seed and clean up the content pages of the plan-009 slice B e2e (real services, e2e database).

Custom pages the e2e makes have "zz-e2e-" slugs and are deleted again. The system pages keep their
published versions (versions are immutable; the e2e database is a throwaway); only the Shipping and
FAQ drafts are emptied, so that "Load suggested text" is offered again.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SLUG_PREFIX = "zz-e2e-"

SCRIPT = r"""
import dataclasses
import json
import sys

import django

django.setup()

from django.core.cache import cache
from django.db import connection
from django.db.models import Max
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.content.page_models import Page, PageKind, PageVersion
from apps.content.services import pages as svc
from apps.core.models import RateBucket
from apps.orders.models import Order

assert connection.settings_dict["NAME"] == "nrgift_e2e_run", connection.settings_dict["NAME"]
MODE, ARG, PREFIX = sys.argv[1], sys.argv[2], sys.argv[3]
owner = User.objects.filter(role=Role.OWNER, is_active=True).order_by("id").first()


def cleanup():
    for page in Page.objects.filter(kind=PageKind.CUSTOM, slug__startswith=PREFIX):
        svc.delete_custom_page(page.pk, actor=owner)


def next_number(key):
    top = PageVersion.objects.filter(page__key=key).aggregate(n=Max("number"))["n"]
    return (top or 0) + 1


def free_limits():
    # rate buckets, and the open-order limit per address / session (as .x/.tmp/e2e_reset_limits.py)
    RateBucket.objects.all().delete()
    cache.clear()
    Order.objects.filter(status="new").exclude(placed_ip_key="").update(
        placed_ip_key="", placed_session_hash=""
    )


out = {}
if MODE == "cleanup":
    cleanup()
    out["left"] = Page.objects.filter(kind=PageKind.CUSTOM, slug__startswith=PREFIX).count()
elif MODE == "reset":
    cleanup()
    free_limits()
    Page.objects.filter(key__in=["shipping", "faq"]).update(
        title_it="", title_en="", meta_it="", meta_en="", body_it="", body_en="", faq=[],
        draft_image_ids=[], draft_digest="", updated_at=timezone.now(),
    )
    out = {key: next_number(key) for key in ("shipping", "faq")}
elif MODE == "limits":
    free_limits()
elif MODE == "publish_terms":
    page = Page.objects.get(key="terms")
    data = svc._starter_input("terms")
    data = dataclasses.replace(data, body_it=data.body_it + f"<p>Revisione e2e {ARG}</p>")
    page = svc.save_draft(page.pk, actor=owner, loaded_at=page.updated_at, data=data).page
    version = svc.publish_page(
        page.pk, actor=owner, loaded_at=page.updated_at, effective_from=None
    )
    out = {"number": version.number, "code": version.code}
elif MODE == "order":
    orders = Order.objects.filter(email=ARG)
    last = orders.order_by("-id").first()
    out = {"count": orders.count()}
    if last:
        out.update(terms=last.terms_version, privacy=last.privacy_version)
print("SEED_JSON=" + json.dumps(out))
"""


def _run(mode: str, arg: str = "") -> dict[str, Any]:
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "e2e_settings",
        "PYTHONPATH": f"{ROOT / '.x' / '.tmp'}{os.pathsep}{ROOT}",
    }
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", SCRIPT, mode, arg, SLUG_PREFIX],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    line = next((x for x in done.stdout.splitlines() if x.startswith("SEED_JSON=")), "")
    assert done.returncode == 0 and line, (done.stderr or done.stdout)[-2500:]
    return json.loads(line[len("SEED_JSON=") :])


def reset_pages() -> dict[str, int]:
    """Delete "zz-e2e-" pages, empty the Shipping and FAQ drafts, clear the limits. Returns the
    number the next version of each will get."""
    return _run("reset")


def cleanup_pages() -> int:
    return _run("cleanup")["left"]


def free_limits() -> None:
    _run("limits")


def publish_terms(stamp: str) -> dict[str, Any]:
    """A new terms version in force now: {"number", "code"}."""
    return _run("publish_terms", stamp)


def order_codes(email: str) -> dict[str, Any]:
    """{"count", "terms", "privacy"} of the newest order of this email."""
    return _run("order", email)
