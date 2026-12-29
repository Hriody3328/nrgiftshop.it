from collections.abc import Iterable
from typing import Any

from django import template

from apps.accounts.models import Role
from apps.catalogue.models import OptionValue, Variant

from .. import menu
from ..catalogue.option_presets import OPTION_PRESETS, Preset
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


@register.simple_tag
def option_presets() -> tuple[Preset, ...]:
    """The ready-made options of the product editor's "Add an option" dialog."""
    return OPTION_PRESETS


@register.simple_tag
def option_value_use(variants: Iterable[Variant], value: OptionValue) -> dict[str, bool]:
    """Whether a variant uses the value (it cannot go), and one with a price (relabelling is the
    owner's). `variants` is the page's list, so this asks the database nothing."""
    using = [v for v in variants if value.pk in (v.value1_id, v.value2_id)]
    return {"used": bool(using), "priced": any(v.price is not None for v in using)}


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
