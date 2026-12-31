from argparse import ArgumentParser
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.portal.release.export import export_copy
from apps.portal.release.spec import CopyError


class Command(BaseCommand):
    help = (
        "Write the approved catalogue, pages (drafts), banners (drafts) and settings to a new "
        "folder, for import_release_copy on the server. Reads only (plan-015 C5)."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument("folder", type=Path)
        parser.add_argument("--with-demo", action="store_true", help="also the demo products")
        parser.add_argument("--with-suppliers", action="store_true")
        parser.add_argument(
            "--skip-product", type=int, action="append", default=[], metavar="ID",
            help="leave this product out (repeat for more)",
        )  # fmt: skip

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            result = export_copy(
                options["folder"],
                with_demo=options["with_demo"],
                skip=options["skip_product"],
                with_suppliers=options["with_suppliers"],
            )
        except CopyError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"Copied products ({len(result.products)}):")
        for pk, name in result.products:
            self.stdout.write(f"  {pk}  {name}")
        self.stdout.write(f"Left out ({len(result.left_out)}):")
        for pk, name in result.left_out:
            self.stdout.write(f"  {pk}  {name}")
        if result.empty_categories:
            names = ", ".join(result.empty_categories)
            self.stdout.write(self.style.WARNING(f"Categories without a product: {names}"))
        for model, count in result.counts.items():
            self.stdout.write(f"{model}: {count}")
        self.stdout.write(f"pictures: {result.files}")
        self.stdout.write("Not copied: orders, payments, customers, users, stock, purchases,")
        self.stdout.write("offers, coupons, published page versions, logs.")
        self.stdout.write("The folder holds the shop's own costs (and suppliers when chosen):")
        self.stdout.write("keep it out of git and delete it after the import.")
