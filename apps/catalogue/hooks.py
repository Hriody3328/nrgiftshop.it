"""Plug-in points for later plans (open / closed): the catalogue imports none of them.

plan-004 registers a variant-created hook (creates the stock row); plans 005 / 010 / 011
register delete blockers. Registration happens in the other app's `AppConfig.ready()`.
"""

from collections.abc import Callable, Sequence

from .models import Variant

VariantCreatedHook = Callable[[Variant], None]
DeleteBlocker = Callable[[Sequence[int]], list[str]]

_variant_created: list[VariantCreatedHook] = []
_delete_blockers: list[DeleteBlocker] = []


def register_variant_created(fn: VariantCreatedHook) -> None:
    if fn not in _variant_created:
        _variant_created.append(fn)


def register_delete_blocker(fn: DeleteBlocker) -> None:
    """`fn(variant_ids)` returns human reasons why these variants cannot be deleted ([] = ok)."""
    if fn not in _delete_blockers:
        _delete_blockers.append(fn)


def fire_variant_created(variant: Variant) -> None:
    """Called by services inside the creating transaction, once per new variant."""
    for fn in list(_variant_created):
        fn(variant)


def delete_blockers(variant_ids: Sequence[int]) -> list[str]:
    reasons: list[str] = []
    for fn in list(_delete_blockers):
        reasons.extend(fn(variant_ids))
    return reasons


def clear_hooks() -> None:
    """For tests."""
    _variant_created.clear()
    _delete_blockers.clear()
