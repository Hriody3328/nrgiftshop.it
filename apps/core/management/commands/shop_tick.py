from typing import Any

from django.core.management.base import BaseCommand

from apps.core import services


class Command(BaseCommand):
    help = "Run the due periodic tasks once (the loop container calls this every minute)."

    def handle(self, *args: Any, **options: Any) -> None:
        if not services.try_tick_lock():
            self.stdout.write("another shop_tick holds the lock; exiting")
            return
        try:
            runs = services.run_due_tasks()
        finally:
            services.release_tick_lock()
        for run in runs:
            status = "ok" if run.ok else "FAILED"
            self.stdout.write(f"{run.task}: {status} {run.detail}".rstrip())
        if not runs:
            self.stdout.write("no task due")
