"""Give the demo products some stock so the storefront shows them as available (dev / e2e only)."""

import uuid
from decimal import Decimal
from itertools import batched
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db.models import Exists, OuterRef
from django.utils import timezone

from apps.catalogue.models import Variant
from apps.stock.models import StockLot
from apps.stock.services._common import SYSTEM
from apps.stock.services.pay_state import PaymentInput
from apps.stock.services.purchases import LineInput, receive_purchase
from apps.stock.services.suppliers import quick_supplier

SUPPLIER_NAME = "Demo"
DEMO_UNIT_COST = Decimal("5.00")


class Command(BaseCommand):
    help = "Receive a demo purchase for the active variants of demo products that have no stock."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--qty", type=int, default=8, help="Units per variant (default 8).")
        parser.add_argument("--force", action="store_true", help="Allow it when DEBUG is off.")

    def handle(self, *args: Any, **options: Any) -> None:
        if getattr(settings, "IS_PRODUCTION", False):  # never on prod, not even with --force
            raise CommandError("Refusing to run on the production settings.")
        if not (settings.DEBUG or options["force"]):
            raise CommandError(
                "Refusing to run with DEBUG off. Use --force on a dev / e2e DB only."
            )
        qty = options["qty"]
        if qty < 1:
            raise CommandError("--qty must be at least 1.")
        stocked = StockLot.objects.filter(variant_id=OuterRef("pk"), voided_at__isnull=True)
        todo = list(
            Variant.objects.filter(product__is_demo=True, active=True)
            .annotate(has_stock=Exists(stocked))
            .filter(has_stock=False)
            .values_list("pk", flat=True)
            .order_by("pk")
        )
        if not todo:
            self.stdout.write("demo variants already stocked: nothing to do")
            return
        supplier = quick_supplier(actor=SYSTEM, name=SUPPLIER_NAME)
        for chunk in batched(todo, int(settings.STOCK_PURCHASE_MAX_LINES), strict=False):
            # the bill total too: a shop that types rates without IVA needs one (plan-018)
            bill = DEMO_UNIT_COST * qty * len(chunk)
            receive_purchase(
                actor=SYSTEM,
                entry_key=uuid.uuid4(),
                supplier_id=supplier.pk,
                date=timezone.localdate(),
                note="Demo stock",
                lines=[LineInput(pk, qty, DEMO_UNIT_COST) for pk in chunk],
                bill_total=bill,
                payment=PaymentInput("cash"),  # demo stock is paid in full (plan-018)
            )
        self.stdout.write(f"received {qty} units for {len(todo)} demo variants")
