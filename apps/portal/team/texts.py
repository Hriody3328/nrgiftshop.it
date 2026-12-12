"""Words for the Users screens: translate the plain-English reasons of `apps.accounts` team
services, and turn activity-log rows into human lines (never an email address or a name)."""

from django.utils.translation import gettext, gettext_noop

from apps.accounts.models import Role
from apps.audit.models import ActivityLog

# Msgids emitted by the team services (listed so makemessages / the .po script find them).
STATIC = (
    gettext_noop("Only the owner can manage users."),
    gettext_noop("Customers are not managed here."),
    gettext_noop("No such user."),
    gettext_noop("The shop must keep at least one active owner."),
    gettext_noop("You cannot change your own role."),
    gettext_noop("You cannot deactivate yourself."),
    gettext_noop("This user was changed by someone else."),
    gettext_noop("A link was sent less than a minute ago."),
    gettext_noop("The user is deactivated."),
    gettext_noop("The email could not be sent."),
    gettext_noop("Invalid input."),
    gettext_noop("Only a staff user's email can be changed here."),
    gettext_noop("Enter a name (up to 150 characters)."),
    gettext_noop("Unknown language."),
    gettext_noop("Unknown role."),
    gettext_noop("Enter a valid email address."),
    gettext_noop("A user with this email already exists."),
    gettext_noop("A user with this username already exists."),
    gettext_noop("Already in use."),
)


def translate(message: str) -> str:
    """Translated text of a team-service message (unknown text is returned unchanged)."""
    return gettext(message)


def _role_label(code: str) -> str:
    try:
        return gettext(Role(code).label)
    except ValueError:
        return code


def history_lines(entry: ActivityLog) -> list[str]:
    """Human lines for one activity-log row about a user."""
    data = entry.data or {}
    action = entry.action
    if action == "user.staff_created":
        return [gettext("Added as staff; an invite link was emailed")]
    if action == "user.role_changed":
        old, new = data.get("from", ""), data.get("role", "")
        return [
            gettext("Role: %(old)s → %(new)s") % {"old": _role_label(old), "new": _role_label(new)}
        ]
    if action == "user.deactivated":
        return [gettext("Deactivated")]
    if action == "user.reactivated":
        return [gettext("Reactivated")]
    if action == "user.profile_updated":
        labels = {
            "full_name": gettext("name"),
            "email": gettext("email"),
            "username": gettext("username"),
            "language": gettext("language"),
        }
        fields = ", ".join(labels.get(f, f) for f in data.get("fields", []))
        return [gettext("Profile changed: %(fields)s") % {"fields": fields}]
    if action == "user.password_reset_requested":
        return [gettext("Password link sent")]
    if action == "user.password_reset_failed":
        return [gettext("Password link could not be sent")]
    return [action]
