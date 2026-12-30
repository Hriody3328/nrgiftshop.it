"""Seed the offers the plan-010 e2e flows use (real services on the e2e database, idempotent).

`seed_offers()` runs a script in a subprocess with the `e2e_settings` module (see conftest.py) and
returns a dict. The same call is safe to repeat: products and offers are found by name / slug, the
ACTIVE offer is re-created only when it has ended, and stock is topped up to 100.

  zz-winter   ACTIVE, ends in 7 days: ZZ Winter Rose (20.00, -25 %, offer qty 5) and ZZ Winter Vase
              (10.00, -25 %, offer qty 5). Max per order is not set.
  zz-spring   SCHEDULED (starts in 3 days) on ZZ Spring Candle (12.00, -10 %, offer qty 10)
  zz-autumn   ENDED on ZZ Autumn Lamp (30.00, -20 %, offer qty 4), created then ended at once
  zz-e2e-*    offers the portal test creates: `cleanup_portal_offers()` ends / deletes them first
              (ZZ Portal Mug, 8.00, is the product the portal test puts on offer)
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]

SCRIPT = r"""
import json
import sys
from datetime import timedelta
from decimal import Decimal

import django

django.setup()

from django.utils import timezone

from apps.accounts.models import Role, User
from apps.catalogue.models import Category, Product
from apps.catalogue.services import products as product_svc
from apps.core.models import RateBucket
from apps.marketing.models import Offer
from apps.marketing.services import offers as svc
from apps.orders.tests.svc import stock_up
from apps.stock.selectors.stock import available_for

MODE = sys.argv[1]
owner = User.objects.filter(role=Role.OWNER, is_active=True).order_by("id").first()
now = timezone.now()


def clean_portal():
    for o in Offer.objects.filter(slug__startswith="zz-e2e-"):
        if o.starts_at > now:
            svc.delete_offer(o.pk, actor=owner)
        elif o.ends_at > now:
            svc.end_now(o.pk, actor=owner)


if MODE == "cleanup":
    clean_portal()
    print("SEED_OK")
    sys.exit(0)

cat = Category.objects.filter(active=True).order_by("id").first()
assert cat is not None, "no active category in the e2e database"


def product(name_it, name_en, price):
    p = Product.objects.filter(name_it=name_it).first()
    if p is None:
        p = product_svc.create_product(
            actor=owner, category=cat, name_it=name_it, name_en=name_en, price=Decimal(price))
    v = p.variants.get()
    if available_for([v.pk]).get(v.pk, 0) < 100:
        stock_up(owner, v, 100)
    return p, v


rose, v_rose = product("ZZ Winter Rosa", "ZZ Winter Rose", "20.00")
vase, v_vase = product("ZZ Winter Vaso", "ZZ Winter Vase", "10.00")
candle, v_candle = product("ZZ Spring Candela", "ZZ Spring Candle", "12.00")
lamp, v_lamp = product("ZZ Autumn Lampada", "ZZ Autumn Lamp", "30.00")
mug, v_mug = product("ZZ Portal Tazza", "ZZ Portal Mug", "8.00")


def make(slug, title_it, title_en, lines, starts_in=None, days=7, end_at_once=False):
    existing = Offer.objects.filter(slug=slug).first()
    if existing is not None:
        return existing
    data = svc.OfferInput(
        title_it=title_it, title_en=title_en, slug=slug,
        subtitle_it="Fino a esaurimento", subtitle_en="While stocks last",
        starts_at=None if starts_in is None else now + timedelta(days=starts_in),
        ends_at=now + timedelta(days=(starts_in or 0) + days),
        lines=tuple(svc.LineInput(v.pk, t, Decimal(val), qty) for v, t, val, qty in lines),
    )
    offer = svc.create_offer(actor=owner, data=data)
    if end_at_once:
        svc.end_now(offer.pk, actor=owner)
    return offer


clean_portal()
# the ENDED one first: its window closes before the others open
ended = make("zz-autumn", "Autunno ZZ", "ZZ Autumn", [(v_lamp, "pct", "20", 4)], end_at_once=True)
winter = Offer.objects.filter(slug="zz-winter").first()
if winter is not None and winter.ends_at <= timezone.now():
    Offer.objects.filter(pk=winter.pk).update(slug=f"zz-winter-old-{winter.pk}")
winter = make(
    "zz-winter", "Inverno ZZ", "ZZ Winter",
    [(v_rose, "pct", "25", 5), (v_vase, "pct", "25", 5)],
)
spring = Offer.objects.filter(slug="zz-spring").first()
if spring is not None and spring.starts_at <= timezone.now():  # it started since: make a new one
    if spring.ends_at > timezone.now():
        svc.end_now(spring.pk, actor=owner)
    Offer.objects.filter(pk=spring.pk).update(slug=f"zz-spring-old-{spring.pk}")
spring = make("zz-spring", "Primavera ZZ", "ZZ Spring", [(v_candle, "pct", "10", 10)],
              starts_in=3, days=7)
RateBucket.objects.all().delete()
out = {
    "winter": winter.slug, "spring": spring.slug, "ended": ended.slug,
    "winter_id": winter.pk, "spring_id": spring.pk, "ended_id": ended.pk,
    "rose": {"slug_it": rose.slug_it, "slug_en": rose.slug_en, "variant_id": v_rose.pk,
             "name_it": rose.name_it, "name_en": rose.name_en, "price": "20.00", "offer": "15.00"},
    "vase": {"slug_it": vase.slug_it, "variant_id": v_vase.pk, "name_it": vase.name_it},
    "mug": {"name_it": mug.name_it, "name_en": mug.name_en, "variant_id": v_mug.pk},
}
print("SEED_JSON=" + json.dumps(out))
print("SEED_OK")
"""


def _run(mode: str) -> str:
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "e2e_settings",
        "PYTHONPATH": f"{ROOT / '.x' / '.tmp'}{os.pathsep}{ROOT}",
    }
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", SCRIPT, mode],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert done.returncode == 0 and "SEED_OK" in done.stdout, (done.stderr or done.stdout)[-2500:]
    return done.stdout


def seed_offers() -> dict[str, Any]:
    out = _run("seed")
    line = next(x for x in out.splitlines() if x.startswith("SEED_JSON="))
    return json.loads(line[len("SEED_JSON=") :])


def cleanup_portal_offers() -> None:
    """End / delete the `zz-e2e-*` offers a previous portal run left behind."""
    _run("cleanup")


def end_offer(offer_id: int) -> None:
    """End a running offer through the service (the way the owner's End now does)."""
    script = SCRIPT.split("MODE = sys.argv[1]")[0]
    code = (
        script
        + "owner = User.objects.filter(role=Role.OWNER, is_active=True).order_by('id').first()\n"
        + f"svc.end_now({int(offer_id)}, actor=owner)\nprint('SEED_OK')\n"
    )
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "e2e_settings",
        "PYTHONPATH": f"{ROOT / '.x' / '.tmp'}{os.pathsep}{ROOT}",
    }
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert done.returncode == 0 and "SEED_OK" in done.stdout, (done.stderr or done.stdout)[-2500:]


def age_session(session_key: str) -> None:
    """Make the password of this e2e session older than the 5 minutes it counts."""
    code = (
        "import django; django.setup()\n"
        "from importlib import import_module\n"
        "from django.conf import settings\n"
        "import sys\n"
        "s = import_module(settings.SESSION_ENGINE).SessionStore(sys.argv[1])\n"
        "rows = s['account_authentication_methods']\n"
        "for r in rows: r['at'] -= 1000\n"
        "s['account_authentication_methods'] = rows\n"
        "s.save()\n"
    )
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "e2e_settings",
        "PYTHONPATH": f"{ROOT / '.x' / '.tmp'}{os.pathsep}{ROOT}",
    }
    subprocess.run(  # noqa: S603
        [sys.executable, "-c", code, session_key], env=env, cwd=ROOT, check=True
    )
