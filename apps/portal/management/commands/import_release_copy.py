from argparse import ArgumentParser
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.portal.release.load import import_copy
from apps.portal.release.spec import CopyError


class Command(BaseCommand):
    help = (
        "Load a folder of export_release_copy into a FRESH, migrated database. All or nothing; "
        "it refuses a database that holds products, orders, customers or stock (plan-015 C5)."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument("folder", type=Path)
        parser.add_argument("--dry-run", action="store_true", help="do everything, then undo it")
        parser.add_argument(
            "--replace-settings", action="store_true",
            help="overwrite shop settings, fees, postcodes and page drafts typed on this server",
        )  # fmt: skip

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            result = import_copy(
                options["folder"], dry_run=options["dry_run"], replace=options["replace_settings"]
            )
        except CopyError as exc:
            raise CommandError(str(exc)) from exc
        for model, count in result.counts.items():
            self.stdout.write(f"{model}: {count}")
        self.stdout.write(f"pictures: {result.files}")
        done = "Trial passed, nothing was kept." if result.dry_run else "Loaded, all checks passed."
        self.stdout.write(self.style.SUCCESS(done))
