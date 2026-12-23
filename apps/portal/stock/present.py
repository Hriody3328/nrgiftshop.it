"""Small presentation helpers shared by the stock screens: language-aware names, variant labels,
thumbnail URLs, the viewer's role. No queries."""

from typing import Any, cast

from django.http import HttpRequest
from django.utils.translation import get_language, gettext

from apps.accounts.models import Role, User
from apps.catalogue.models import ProductImage
from apps.stock.errors import PermissionDeniedError, StockError, ValidationFailed
from apps.stock.selectors.purchases import HistoryRefs

from . import texts


def current_user(request: HttpRequest) -> User:
    return cast(User, request.user)


def is_owner(request: HttpRequest) -> bool:
    return current_user(request).role == Role.OWNER


def _english() -> bool:
    return (get_language() or "it")[:2] == "en"


def _pick(it: Any, en: Any) -> str:
    return str((en or it or "") if _english() else (it or ""))


def thumb_url(name: str | None) -> str:
    """Public URL of a stored thumbnail path ("" when the product has no photo)."""
    if not name:
        return ""
    return str(ProductImage._meta.get_field("thumb").storage.url(name))  # type: ignore[attr-defined]


def label_of(row: dict[str, Any]) -> str:
    """ "Red / M" from the option columns v1_it / v1_en / v2_it / v2_en of a selector row."""
    parts = [_pick(row.get("v1_it"), row.get("v1_en")), _pick(row.get("v2_it"), row.get("v2_en"))]
    return " / ".join(p for p in parts if p)


def dress(row: dict[str, Any]) -> dict[str, Any]:
    """A selector row plus `name`, `label` and `thumb_url` for the current language."""
    out = dict(row)
    out["name"] = _pick(row.get("name_it"), row.get("name_en"))
    out["label"] = label_of(row)
    out["thumb_url"] = thumb_url(row.get("thumb"))
    return out


def history_names(refs: HistoryRefs) -> texts.HistoryNames:
    """Names a history shows: "Rosa · Red / M" and the SKU per variant, supplier names, lines."""
    variants: dict[int, tuple[str, str]] = {}
    for variant_id, row in refs.variants.items():
        name, label = _pick(row.get("name_it"), row.get("name_en")), label_of(row)
        variants[variant_id] = (f"{name} · {label}" if label else name, str(row.get("sku") or ""))
    return texts.HistoryNames(suppliers=refs.suppliers, lines=refs.lines, variants=variants)


def status_for(exc: StockError) -> int:
    """Portal mapping of a stock error: 403, 422 for bad input, 409 for everything else."""
    if isinstance(exc, PermissionDeniedError):
        return 403
    if isinstance(exc, ValidationFailed):
        return 422
    return 409


def banner(exc: StockError) -> list[str]:
    """Translated reasons of a stock error, for the page banner."""
    return [texts.translate(r) for r in exc.reasons] or [gettext("Something went wrong.")]
