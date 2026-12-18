"""Seed the coupons the plan-011 storefront e2e flows use (ORM on the e2e database, idempotent).

`seed_coupons()` runs a script in a subprocess with the `e2e_settings` module (see conftest.py)
and clears the rate buckets so the apply limits (10 per session / 20 per IP) start empty.

  E2EXMAS10    10 % off, no end, unlimited uses per customer
  E2EEXPIRED   ended yesterday (hard error: "scaduto", the code is cleared)
  E2EMINBIG    EUR 1 off with a EUR 5,000 minimum (soft error: the code is kept)
"""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CODES = {"ok": "E2EXMAS10", "expired": "E2EEXPIRED", "minimum": "E2EMINBIG"}

SCRIPT = r"""
from datetime import timedelta
from decimal import Decimal

import django

django.setup()

from django.utils import timezone

from apps.core.models import RateBucket
from apps.marketing.models import Coupon

now = timezone.now()
common = dict(status="active", starts_at=now - timedelta(days=3), ends_at=None, min_subtotal=None,
              max_uses=None, max_uses_per_customer=None, personal=False, updated_at=now,
              applies_to="all", max_discount=None, text_it="", text_en="")
rows = {
    "E2EXMAS10": dict(name="E2E ten percent", kind="percent", value=Decimal("10")),
    "E2EEXPIRED": dict(name="E2E expired", kind="percent", value=Decimal("10"),
                       ends_at=now - timedelta(days=1)),
    "E2EMINBIG": dict(name="E2E minimum", kind="amount", value=Decimal("1.00"),
                      min_subtotal=Decimal("5000.00")),
}
for code, extra in rows.items():
    Coupon.objects.update_or_create(code=code, defaults={**common, **extra})
RateBucket.objects.all().delete()
print("SEED_OK")
"""


def seed_coupons() -> dict[str, str]:
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "e2e_settings",
        "PYTHONPATH": f"{ROOT / '.x' / '.tmp'}{os.pathsep}{ROOT}",
    }
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", SCRIPT],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    assert done.returncode == 0 and "SEED_OK" in done.stdout, (done.stderr or done.stdout)[-2500:]
    return CODES
