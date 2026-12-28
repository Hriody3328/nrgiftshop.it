from typing import Any

from django import template

from apps.accounts.models import Role

from .. import menu
from ..payments.selectors import choice_label

register = template.Library()


@register.simple_tag(takes_context=True)
def portal_nav(context: template.Context) -> dict[str, Any]:
    """Navigation for the current user; `show` is False for anonymous users and customers."""
    request = context.get("request")
    user = getattr(request, "user", None)
    role = getattr(user, "role", None)
    if (
        request is None
        or not (user and user.is_authenticated and user.is_active)
        or role
        not in (
            Role.OWNER,
            Role.STAFF,
        )
    ):
        return {"show": False}
    visible = [i for g in menu.groups_for(role) for i in g.items] + [menu.HOME]
    # Active item = the longest URL prefix of the current path.
    path = request.path
    matches = [
        i
        for i in visible
        if path == i.url or (i.url != menu.PORTAL_PREFIX and path.startswith(i.url))
    ]
    active = max(matches, key=lambda i: len(i.url)).key if matches else ""
    groups = menu.groups_for(role)
    active_group = next((g.key for g in groups if any(i.key == active for i in g.items)), "")
    return {
        "show": True,
        "home": menu.HOME,
        "groups": groups,
        "active_group": active_group,
        "bottom": menu.bottom_bar_for(role),
        "quick_add": menu.quick_add_for(role),
        "active": active,
        "is_owner": role == Role.OWNER,
    }


@register.filter
def pay_label(value: Any, kind: str) -> str:
    """`{{ attempt.status|pay_label:"attempt_status" }}`: a stored choice value, translated."""
    return choice_label(kind, str(value))


@register.filter
def en(obj: Any, field: str) -> str:
    """The English text of a bilingual field (`name` → `name_en`), else the Italian one.

    The portal shows catalogue names in English (D0012, owner 2026-12-28).
    Use: `{{ product|en:"name" }}`."""
    if obj is None:
        return ""
    return getattr(obj, f"{field}_en", "") or getattr(obj, f"{field}_it", "") or ""
