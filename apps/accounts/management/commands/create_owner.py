from getpass import getpass
from typing import Any

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.accounts import services
from apps.accounts.services import (
    DuplicateEmailError,
    DuplicateUsernameError,
    OwnerAlreadyExistsError,
)


class Command(BaseCommand):
    help = "Create the shop owner (refuses a second active owner unless --force)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--email", required=True)
        parser.add_argument("--username", default="", help="Optional login name (not the email).")
        parser.add_argument("--full-name", default="")
        parser.add_argument("--language", default="it", choices=["it", "en"])
        parser.add_argument("--password", help="For tests/automation; prompted when omitted.")
        parser.add_argument("--force", action="store_true", help="Allow an additional owner.")

    def handle(self, *args: Any, **options: Any) -> None:
        password = options["password"]
        if password is None:
            password = getpass("Password: ")
            if password != getpass("Password (again): "):
                raise CommandError("Passwords do not match.")
        try:
            user = services.create_owner(
                options["email"],
                password,
                full_name=options["full_name"],
                language=options["language"],
                force=options["force"],
                username=options["username"],
            )
        except (OwnerAlreadyExistsError, DuplicateEmailError, DuplicateUsernameError) as exc:
            raise CommandError(str(exc)) from exc
        except ValidationError as exc:
            raise CommandError("; ".join(exc.messages)) from exc
        self.stdout.write(self.style.SUCCESS(f"Owner created (id {user.pk})."))
