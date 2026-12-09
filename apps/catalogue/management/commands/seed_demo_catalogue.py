from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.catalogue.seed import loader


class Command(BaseCommand):
    help = "Load the 52 demo products with their categories, occasions and recipients."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--images",
            choices=["download", "placeholder", "none"],
            default="download",
            help="download (default, placeholder per failed image), placeholder (offline), "
            "or none (products stay inactive).",
        )
        parser.add_argument("--remove", action="store_true", help="Delete the demo products.")
        parser.add_argument("--yes", action="store_true", help="Do not ask to confirm --remove.")

    def handle(self, *args: Any, **options: Any) -> None:
        if options["yes"] and not options["remove"]:
            raise CommandError("--yes only goes with --remove.")
        if options["remove"]:
            self._remove(assume_yes=options["yes"])
            return
        report = loader.load(images_mode=options["images"])
        for line in report.lines():
            self.stdout.write(line)

    def _remove(self, *, assume_yes: bool) -> None:
        def confirm(count: int) -> bool:
            if assume_yes:
                return True
            answer = input(f"Delete {count} demo products? Type 'yes' to continue: ")
            return answer.strip().lower() == "yes"

        deleted, problems = loader.remove_demo(confirm=confirm)
        self.stdout.write(f"demo products deleted: {deleted}")
        for problem in problems:
            self.stdout.write(f"problem: {problem}")
