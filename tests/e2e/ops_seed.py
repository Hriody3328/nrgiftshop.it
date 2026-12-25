"""Seed one day of shop work for the plan-008 Build A e2e tests (ORM, no clicking through checkout).

`seed_day()` runs a script in a subprocess on the e2e database (settings `e2e_settings`, see
`conftest.py`) and returns a dict of order numbers and URLs. Every call makes new rows (a unique
tag), so it is repeatable. The staff user is `e2e-ops-staff@example.it` (English portal); the
orders are placed by new Verified customers and confirmed by the OWNER, so the own-order rules
never block the staff user.

States made:
  c_new         express pay-later, New (the staff confirms it)
  express_conf  express pay-later, Confirmed, balance due, never confirmed by staff
  standard_conf standard, Confirmed, with a guest access token (customer page)
  pickup_conf   pickup pay-later, Confirmed and fully paid in cash (deliver needs the PIN)
  cancel_decline / cancel_approve  New orders with an open customer cancel request
  switch_c      express option A, New, unpaid (owner: Switch to pay-later)
  cancelling    pickup, paid 25.00 in cash, then cancelled by the owner: status Cancelling
  counter       a finished counter sale (receipt page)
  tax_free      a finished counter sale with a Tax Free record (the monthly list)

Also `supplier_id` / `supplier`: a supplier with one purchase (its ledger).
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
STAFF_EMAIL = "e2e-ops-staff@example.it"
STAFF_PASSWORD = "E2e-Ops-Staff-Pass-12345"

SCRIPT = r"""
import itertools
import json
import uuid
from decimal import Decimal

import django

django.setup()

from django.conf import settings
from django.utils import timezone
from django.utils.translation import override
from django.urls import reverse

from apps.accounts import services as acc
from apps.accounts.actors import SYSTEM
from apps.accounts.models import Role, User
from apps.catalogue.models import Category
from apps.catalogue.services import products
from apps.core.models import RateBucket
from apps.orders import tokens
from apps.orders.models import Order
from apps.orders.pin import pin_for
from apps.orders.services import cancel_request, counter, ledger, lifecycle, tax_free
from apps.orders.tests.svc import place, stock_up
from apps.shop import selectors as shop_selectors
from apps.stock.services import purchases, suppliers
from apps.shop.models import CapKind, CapZone, ShippingMethod, ShopSettings

STAFF = ("{staff_email}", "{staff_password}")
tag = uuid.uuid4().hex[:6].upper()
n = itertools.count(1)

RateBucket.objects.all().delete()
owner = User.objects.filter(role=Role.OWNER, is_active=True).order_by("id").first()
staff = User.objects.filter(email=STAFF[0]).first()
if staff is None:
    staff = acc.create_staff(STAFF[0], STAFF[1], full_name="E2E Ops Staff", language="en")
else:
    staff.set_password(STAFF[1])
    staff.is_active = True
    staff.language = "en"
    staff.save(update_fields=["password", "is_active", "language"])

ShopSettings.objects.get_or_create(pk=1)
for code, fee, sort in (("standard", "5.90", 0), ("express", "9.90", 1), ("pickup", "0.00", 2)):
    ShippingMethod.objects.get_or_create(
        code=code, defaults=dict(name_it=code, name_en=code, fee=Decimal(fee), sort=sort))
CapZone.objects.get_or_create(kind=CapKind.EXPRESS, cap="50100")
CapZone.objects.get_or_create(kind=CapKind.COD, cap="50100")


from apps.orders.tests import svc  # noqa: E402

svc._n = itertools.count(int(uuid.uuid4().int % 10**9))  # unique `cust<n>` emails on every run


def customer(verified=True):
    return svc.make_customer(verified=verified, registered=True)


cat = Category.objects.order_by("id").first()
rosa = products.create_product(
    actor=owner, category=cat, name_it=f"P8 Rosa {{tag}}", price=Decimal("25.00"))
vaso = products.create_product(
    actor=owner, category=cat, name_it=f"P8 Vaso {{tag}}", price=Decimal("12.50"))
v_rosa = rosa.variants.get()
v_vaso = vaso.variants.get()
stock_up(owner, v_rosa, 200)
stock_up(owner, v_vaso, 200)


def c_order(delivery, qty=2, variant=v_rosa):
    return place((variant, qty), option="C", delivery=delivery, cap="50100",
                 ip=f"ip-{{tag}}-{{next(n)}}", session=f"s-{{tag}}-{{next(n)}}",
                 user=customer(), email=f"buyer-{{tag}}-{{next(n)}}@example.test").order


out = {{"tag": tag, "staff": STAFF[0], "staff_password": STAFF[1],
        "rosa": f"P8 Rosa {{tag}}", "vaso": f"P8 Vaso {{tag}}"}}

c_new = c_order("express")
out["c_new"] = c_new.number
out["customer_id"] = c_new.user_id

express_conf = lifecycle.confirm_c(c_order("express", 3), actor=owner)
out["express_conf"] = express_conf.number

placed = place((v_rosa, 1), option="A", delivery="standard", cap="50100",
               ip=f"ip-{{tag}}-{{next(n)}}", session=f"s-{{tag}}-{{next(n)}}",
               user=customer(False), email=f"std-{{tag}}@example.test")
std = Order.objects.get(pk=placed.order.pk)
raw = tokens.new_raw_token()
Order.objects.filter(pk=std.pk).update(
    status="confirmed", confirmed_at=timezone.now(),
    access_token_hash=tokens.hash_token(raw), token_expires_at=None)
std.refresh_from_db()
out["standard_conf"] = std.number
with override("it"):
    out["standard_track"] = reverse("storefront:order", args=[std.number]) + "?t=" + raw

pickup = lifecycle.confirm_c(c_order("pickup", 1), actor=owner)
ledger.record_staff_payment(pickup, method="cash", amount=pickup.total, actor=owner)
pickup.refresh_from_db()
out["pickup_conf"] = pickup.number
out["pickup_pin"] = pin_for(pickup.pk, pickup.pin_version)

for key in ("cancel_decline", "cancel_approve"):
    order = c_order("pickup", 1)
    cancel_request.request_cancellation(
        order_id=order.pk, customer=order.user, reason="Changed my mind")
    out[key] = order.number

sw = place((v_rosa, 1), option="A", delivery="express", cap="50100", user=customer(),
           ip=f"ip-{{tag}}-{{next(n)}}", session=f"s-{{tag}}-{{next(n)}}",
           email=f"sw-{{tag}}@example.test").order
out["switch_c"] = sw.number

canc = lifecycle.confirm_c(c_order("pickup", 1), actor=owner)
ledger.record_staff_payment(canc, method="cash", amount=canc.total, actor=owner)
lifecycle.start_cancel(canc, actor=owner, reason="E2E cancel with money")
canc.refresh_from_db()
out["cancelling"] = canc.number
out["cancelling_status"] = canc.status

sale = counter.create_counter_sale(
    [counter.QuoteItem(v_rosa.pk, 1)], counter.CounterPayment("cash"), actor=staff)
out["counter"] = sale.number

tf_sale = counter.create_counter_sale(
    [counter.QuoteItem(v_rosa.pk, 3)], counter.CounterPayment("cash"), actor=staff)
tax_free.add_tax_free(
    tf_sale, actor=staff, operator=shop_selectors.get_settings().tax_free_operators[0],
    form_number=f"P8-{{tag}}")
out["tax_free"] = tf_sale.number

supplier = suppliers.create_supplier(actor=owner, name=f"P8 Fornitore {{tag}}")
purchases.receive_purchase(
    actor=owner, entry_key=uuid.uuid4(), supplier_id=supplier.pk, date=timezone.localdate(),
    lines=[purchases.LineInput(v_vaso.pk, 2, Decimal("4.00"))])
out["supplier_id"] = supplier.pk
out["supplier"] = supplier.name

RateBucket.objects.all().delete()
print("SEED_JSON " + json.dumps(out))
"""


def seed_day() -> dict[str, Any]:
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "e2e_settings",
        "PYTHONPATH": f"{ROOT / '.x' / '.tmp'}{os.pathsep}{ROOT}",
    }
    script = SCRIPT.format(staff_email=STAFF_EMAIL, staff_password=STAFF_PASSWORD)
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    assert done.returncode == 0, (done.stderr or done.stdout)[-2500:]
    line = next(ln for ln in done.stdout.splitlines() if ln.startswith("SEED_JSON "))
    return json.loads(line[len("SEED_JSON ") :])


def rewind_online_marker(email: str) -> None:
    """Put a user's "Online tab last opened" marker a day back on the e2e database, so the orders
    seeded today count as new on the badge."""
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "e2e_settings",
        "PYTHONPATH": f"{ROOT / '.x' / '.tmp'}{os.pathsep}{ROOT}",
    }
    code = (
        "import django, sys; django.setup(); from datetime import timedelta; "
        "from django.utils import timezone; from apps.accounts.models import User; "
        "from apps.portal.models import OnlineSeenMarker; "
        "OnlineSeenMarker.objects.update_or_create(user=User.objects.get(email=sys.argv[1]), "
        "defaults={'online_seen_at': timezone.now() - timedelta(days=1)})"
    )
    subprocess.run([sys.executable, "-c", code, email], cwd=ROOT, env=env, check=True, timeout=180)  # noqa: S603


def clear_rate_buckets() -> None:
    """Forget the shop's rate buckets and allauth's login limits (they live in the cache)."""
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "e2e_settings",
        "PYTHONPATH": f"{ROOT / '.x' / '.tmp'}{os.pathsep}{ROOT}",
    }
    code = (
        "import django; django.setup(); from django.core.cache import cache; "
        "from apps.core.models import RateBucket; RateBucket.objects.all().delete(); cache.clear()"
    )
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, check=True, timeout=180)  # noqa: S603


def set_owner_language(code: str) -> str:
    """Set the owner's portal language on the e2e database; returns the previous one."""
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "e2e_settings",
        "PYTHONPATH": f"{ROOT / '.x' / '.tmp'}{os.pathsep}{ROOT}",
    }
    code_py = (
        "import django; django.setup(); from apps.accounts.models import Role, User; "
        "u = User.objects.filter(role=Role.OWNER, is_active=True).order_by('id').first(); "
        f"print('PREV=' + u.language); User.objects.filter(pk=u.pk).update(language={code!r})"
    )
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code_py],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=True,
    )
    return next(ln for ln in done.stdout.splitlines() if ln.startswith("PREV="))[5:]
