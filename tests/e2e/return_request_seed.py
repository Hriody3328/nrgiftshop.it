# ruff: noqa: E402  (Django must be set up before the app imports)
"""Seed for tests/e2e/test_return_request_ui.py: one delivered online order of the demo customer.

Run it against the e2e database only; it refuses any other. Prints `SEED_JSON {...}`.
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import django

django.setup()

from django.db import connection

from apps.accounts.actors import SYSTEM
from apps.accounts.models import User
from apps.accounts.services import grant_verified
from apps.catalogue.models import Variant
from apps.catalogue.public_selectors import public_products
from apps.core.models import RateBucket
from apps.orders.pin import pin_for
from apps.orders.selectors import balance
from apps.orders.services import lifecycle
from apps.orders.tests.svc import place, stock_up

if "e2e" not in str(connection.settings_dict["NAME"]):
    sys.exit("this seed runs on the e2e database only")

owner = User.objects.get(email="e2e-owner@example.it")
buyer = User.objects.get(email=os.environ.get("E2E_CUSTOMER_EMAIL", "e2e-customer@example.it"))
grant_verified(buyer, "owner", actor=SYSTEM)
variants = list(
    Variant.objects.filter(
        product__in=public_products(), product__returnable=True, price__lt=30
    ).select_related("product")[:2]
)
for variant in variants:
    stock_up(owner, variant, 10)
placed = place(
    *((variant, 2) for variant in variants),
    option="C",
    delivery="pickup",
    user=buyer,
    email=buyer.email,
)
order = lifecycle.confirm_c(placed.order, actor=owner)
lifecycle.ready(order, actor=owner)
order.refresh_from_db()
lifecycle.collect_and_deliver(
    order,
    actor=owner,
    method="cash",
    amount=balance(order).balance,
    pin=pin_for(order.pk, order.pin_version),
)
RateBucket.objects.all().delete()
print("SEED_JSON " + json.dumps({"number": order.number}))
