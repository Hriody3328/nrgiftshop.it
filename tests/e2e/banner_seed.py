"""Seed and clean up the banners of the plan-009 e2e (real services on the e2e database).

Every banner the e2e makes has "ZZ e2e" in its name (a duplicate is "Copy of ZZ e2e ...").
`cleanup_banners()` removes them with their files; `seed_live_banner()` publishes a hero through the
services; `foreign_live()` names banners of other runs or people that would break the defaults.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PREFIX = "ZZ e2e"

SCRIPT = r"""
import io
import json
import sys

import django

django.setup()

from django.core.files.base import ContentFile
from django.utils import timezone
from PIL import Image

from apps.accounts.models import Role, User
from apps.content import selectors
from apps.content.banner_models import Banner
from apps.content.services import banners as svc

MODE, ARG, PREFIX = sys.argv[1], sys.argv[2], sys.argv[3]
owner = User.objects.filter(role=Role.OWNER, is_active=True).order_by("id").first()


def cleanup():
    for b in Banner.objects.filter(name__contains=PREFIX):
        now = timezone.now()
        if b.status == "published" and (b.ends_at is None or b.ends_at > now):
            if b.starts_at > now:
                svc.unpublish_banner(b.pk, actor=owner)
            else:
                svc.end_banner(b.pk, actor=owner)
        svc.delete_banner(b.pk, actor=owner)


out = {}
if MODE == "cleanup":
    cleanup()
    out["left"] = Banner.objects.filter(name__contains=PREFIX).count()
elif MODE == "foreign":
    live = selectors.live_banners(timezone.now()).values()
    out["names"] = [b.name for b in live if PREFIX not in b.name]
elif MODE == "seed":
    cleanup()
    buf = io.BytesIO()
    Image.new("RGB", (1920, 800), (60, 30, 35)).save(buf, "JPEG", quality=85)
    data = svc.BannerInput(
        slot="hero", name=f"{PREFIX} {ARG}",
        headline_it=f"Regalo di prova {ARG}", headline_en=f"Test gift {ARG}",
        cta_text_it="Scopri", cta_text_en="Discover", cta_kind="shop",
        image=ContentFile(buf.getvalue(), name="hero.jpg"),
    )
    b = svc.create_banner(actor=owner, data=data)
    b = svc.publish_banner(b.pk, actor=owner, loaded_at=b.updated_at)
    out = {"id": b.pk, "name": b.name, "headline_it": b.headline_it, "headline_en": b.headline_en}
print("SEED_JSON=" + json.dumps(out))
"""


def _run(mode: str, arg: str = "") -> dict[str, Any]:
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "e2e_settings",
        "PYTHONPATH": f"{ROOT / '.x' / '.tmp'}{os.pathsep}{ROOT}",
    }
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", SCRIPT, mode, arg, PREFIX],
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


def cleanup_banners() -> int:
    """Delete every "ZZ e2e" banner; returns how many are left (0)."""
    return _run("cleanup")["left"]


def foreign_live() -> list[str]:
    return _run("foreign")["names"]


def seed_live_banner(stamp: str) -> dict[str, Any]:
    """A published hero with an image (after cleaning up older "ZZ e2e" banners)."""
    return _run("seed", stamp)
