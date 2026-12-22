"""One-time conversion (plan-020, Review 3 item 2): every live purchase WITH a supplier that is
overpaid (an edit lowered its total below what was paid) turns the extra into supplier credit,
the way `update_purchase` does it now. Run once after the deploy, with the owner's OK:

    python manage.py convert_overpaid --dry-run    # list what would change, write nothing
    python manage.py convert_overpaid              # convert, one transaction per purchase

Actor SYSTEM (no person; voids are stamped with the first active owner). Idempotent: a purchase
that is no longer overpaid is skipped, so a second run changes nothing. A purchase that would
exceed MAX_PAYMENTS rows is reported and left as it was (still shown as Overpaid).
"""

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction
from django.db.models import F

from apps.accounts.models import Role, User
from apps.stock import rules
from apps.stock.errors import ValidationFailed
from apps.stock.models import Purchase
from apps.stock.selectors.purchases import with_money
from apps.stock.services._common import SYSTEM, log
from apps.stock.services.credit import release_excess
from apps.stock.services.pay_state import refresh_pay_state


class Command(BaseCommand):
    help = "Turn the extra of every overpaid purchase that has a supplier into supplier credit."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run", action="store_true", help="List what would be converted; write nothing."
        )

    def handle(self, *args: Any, **options: Any) -> None:
        dry = options["dry_run"]
        if not dry and not User.objects.filter(role=Role.OWNER, is_active=True).exists():
            raise CommandError("There is no active owner to stamp the voids with.")
        rows = list(
            with_money(Purchase.objects.filter(voided_at__isnull=True, supplier_id__isnull=False))
            .filter(paid__gt=F("payable"))  # type: ignore[misc]
            .order_by("pk")
            .values("pk", "number", "payable", "paid")  # type: ignore[misc]
        )
        if not rows:
            self.stdout.write("no overpaid purchase with a supplier: nothing to do")
            return
        converted = skipped = 0
        for row in rows:
            extra = rules.overpaid(row["payable"], row["paid"])
            if dry:
                self.stdout.write(f"would convert {extra} of {row['number']} (id {row['pk']})")
                continue
            try:
                done = self._convert(row["pk"])
            except ValidationFailed:
                skipped += 1
                self.stderr.write(f"skipped {row['number']}: too many payment rows")
                continue
            if done is None:
                continue  # no longer overpaid
            converted += 1
            self.stdout.write(f"converted {done} of {row['number']} (id {row['pk']})")
        if dry:
            self.stdout.write(
                f"{len(rows)} purchase(s) would be converted (dry run, nothing written)"
            )
        else:
            self.stdout.write(f"converted {converted} purchase(s), skipped {skipped}")

    @staticmethod
    def _convert(purchase_id: int) -> str | None:
        with transaction.atomic():
            purchase = Purchase.objects.select_for_update(of=("self",)).get(pk=purchase_id)
            released = release_excess(purchase, who=SYSTEM)
            if not released.total:
                return None
            refresh_pay_state(purchase, touch=True)
            log(
                SYSTEM,
                "stock.overpaid_converted",
                object_type="stock.purchase",
                object_id=purchase.pk,
                data={"trimmed": str(released.trimmed), "converted": str(released.converted)},
            )
        return str(released.total)
