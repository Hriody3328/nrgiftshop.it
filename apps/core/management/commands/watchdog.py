from typing import Any

from django.core.management.base import BaseCommand

from apps.core import services


class Command(BaseCommand):
    help = "One watchdog pass (the watchdog container loops this every 2 minutes)."

    def handle(self, *args: Any, **options: Any) -> None:
        result = services.run_watchdog()
        self.stdout.write(f"opened={result['opened']} recovered={result['recovered']}")
