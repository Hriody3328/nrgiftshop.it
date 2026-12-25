"""Customers list, customer detail and the owner's Mark / Remove Verified (plan-008 F19).

Thin: parse the query, call the selectors, render. Staff may read; the Verified history shows the
reasons to the owner only. The write sits behind `require_role(owner)` (outermost: staff get a 403
and never a password prompt) and allauth `reauthentication_required()` without `allow_get`. A POST
that hit the password wall is replayed by allauth later, so the form carries a signed issue time
(`formage`): an old form, or one issued before the session's latest password, writes nothing. The
service is idempotent as well (a second call changes nothing)."""

from typing import Any

from allauth.account.decorators import reauthentication_required
from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.orders import customer_list_selectors as sel
from apps.orders.errors import OrderError, ValidationFailed
from apps.orders.services import verified
from apps.portal.orders import formage, present
from apps.portal.orders.views import fail, protect, see_other
from apps.portal.stock.pager import numbered_pager, paginate
from apps.portal.views import PORTAL_ROLES

from . import selectors as list_selectors
from .forms import ListQuery, VerifiedForm

ORDERS_PER_PAGE = 10  # the customer page's orders; the list uses the rows-per-page menu
FORM_SCOPE = "customer-verified"
LEVEL_LABELS = {
    "guest": gettext_lazy("Guest"),
    "registered": gettext_lazy("Registered"),
    "verified": gettext_lazy("Verified"),
}
# the filter cards above the list: (GET key, value, label, icon); each carries how many customers
# it holds. The levels, then joined this month and closed accounts (owner 2026-12-25); the owner
# also gets the "To collect" amount card in front.
# Due (customers with an open balance; the owner sees its amount under it) is switched off (owner
# 2026-12-25: "comment it, we enable it later"): uncomment its line to show it again. Everything
# behind it stays on (`?show=due`, its count, its amount, the tests), and _cards.html shows the
# amount of any card that carries one.
LIST_CARDS = (
    ("level", "", gettext_lazy("All"), "layers"),
    ("level", "guest", LEVEL_LABELS["guest"], "mail"),
    ("level", "registered", LEVEL_LABELS["registered"], "check"),
    ("level", "verified", LEVEL_LABELS["verified"], "user-shield"),
    # ("show", "due", gettext_lazy("Due"), "alert"),
    ("show", "month", gettext_lazy("This month"), "clock"),
    ("show", "inactive", gettext_lazy("Inactive"), "lock"),
)


def _initials(name: str) -> str:
    """The avatar's letters: the first letters of the first two words, or a word's first two."""
    words = [w for w in name.replace("-", " ").split() if w[:1].isalnum()]
    if not words:
        return "?"
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[1][0]).upper()


def _row(r: sel.CustomerRow) -> dict[str, Any]:
    if r.verified and not r.complete:
        label, cls = _("Verified (profile incomplete)"), "verified-incomplete"
    else:
        label, cls = LEVEL_LABELS[r.level], "" if r.level == "verified" else "off"
    return {
        "id": r.user_id,
        "url": reverse("portal:customer_detail", kwargs={"user_id": r.user_id}),
        "name": r.name or r.email,
        "email": r.email if r.name else "",
        "phone": r.phone,
        "initials": _initials(r.name or r.email),
        "tone": r.user_id % 5,
        "level": r.level,
        "level_label": label,
        "level_class": cls,
        "incomplete": r.verified and not r.complete,
        "orders": r.orders,
        "paid": r.paid,
        "open_balance": r.open_balance,
        "active": r.active,
    }


def _pager(page: Any, link: Any) -> dict[str, Any]:
    return {
        "total": page.paginator.count,
        "first": page.start_index(),
        "last": page.end_index(),
        "prev": link(page.previous_page_number()) if page.has_previous() else "",
        "next": link(page.next_page_number()) if page.has_next() else "",
        "show": page.paginator.num_pages > 1,
    }


# --- the list -----------------------------------------------------------------------------------
@require_role(*PORTAL_ROLES)
@require_GET
def customers_list(request: HttpRequest) -> HttpResponse:
    query = ListQuery.from_get(request.GET)
    today = timezone.localdate()
    page, per_page = paginate(
        present.current_user(request),
        list_selectors.with_show(sel.customer_rows(query.q, query.level), query.show, today=today),
        "customers",
        query.page,
    )
    list_url = reverse("portal:customers")

    def link(number: int | None) -> str:
        return query.url(list_url, page=str(number) if number else None)

    pager = numbered_pager(
        page, link, key="customers", per_page=per_page, next_url=query.url(list_url)
    )
    # the phones' scroll window (stock/_more.html, catalogue.js) appends "&page=N", so its base
    # URL always carries a "?"
    if "?" not in pager["page_url"]:
        pager["page_url"] += "?"
    # a back / forward restore asks for the whole page: the rows alone would be cached as it
    restoring = request.headers.get("HX-History-Restore-Request") == "true"
    partial = bool(request.headers.get("HX-Request")) and not restoring
    # the cards' numbers for the same search (one query; the owner's money one more); the
    # search's partial answer swaps them too (out of band), so their links keep the typed words
    counts = list_selectors.card_counts(query.q, today=today)
    owed = due_amount = None
    if present.is_owner(request):
        owed, due_amount = list_selectors.owed(query.q)
    open_card = ("show", query.show) if query.show else ("level", query.level)
    context: dict[str, Any] = {
        "rows": [_row(r) for r in sel.with_money(list(page.object_list))],
        "pager": pager,
        "query": query,
        "list_url": list_url,
        "oob": partial,
        "owed": owed,
        "cards": [
            {
                "key": value or "all",
                "label": label,
                "icon": icon,
                # a card sets its own key and drops the other one: level or show, never both
                "url": query.url(list_url, **{"level": None, "show": None, param: value}),
                "on": (param, value) == open_card,
                "count": counts[value or "all"],
                "amount": due_amount if value == "due" else None,
            }
            for param, value, label, icon in LIST_CARDS
        ],
    }
    response = render(
        request,
        "portal/customers/_rows.html" if partial else "portal/customers/list.html",
        context,
    )
    patch_vary_headers(response, ("HX-Request",))
    return protect(response)


# --- the detail ---------------------------------------------------------------------------------
@require_role(*PORTAL_ROLES)
@require_GET
def customer_detail(request: HttpRequest, user_id: int) -> HttpResponse:
    owner = present.is_owner(request)
    card = sel.customer_card(user_id, with_reasons=owner)
    if card is None:
        raise Http404("No such customer")
    page = Paginator(sel.customer_orders(user_id), ORDERS_PER_PAGE).get_page(
        request.GET.get("page")
    )
    base = reverse("portal:customer_detail", kwargs={"user_id": user_id})

    def link(number: int) -> str:
        return f"{base}?page={number}" if number > 1 else base

    row = _row(card.row)
    context: dict[str, Any] = {
        "c": row,
        "phone": card.row.phone,
        "tel": present.tel_href(card.row.phone),
        "whatsapp": present.whatsapp_href(card.row.phone),
        "verified": card.row.verified,
        "verified_at": card.verified_at,
        "joined": card.joined,
        "active": card.row.active,
        "history": card.history,
        "owner": owner,
        "orders": [present.list_row(o) for o in page.object_list],
        "pager": _pager(page, link),
        "list_url": reverse("portal:customers"),
        "grant_url": reverse(
            "portal:customer_verified", kwargs={"user_id": user_id, "action": "grant"}
        ),
        "revoke_url": reverse(
            "portal:customer_verified", kwargs={"user_id": user_id, "action": "revoke"}
        ),
    }
    return protect(render(request, "portal/customers/detail.html", context), form=False)


# --- Mark / Remove Verified (owner, re-auth) ----------------------------------------------------
def _confirm_page(
    request: HttpRequest,
    card: sel.CustomerCard,
    action: str,
    *,
    status: int = 200,
    error: str = "",
    posted: str = "",
) -> HttpResponse:
    grant = action == "grant"
    user_id = card.row.user_id
    context = {
        "c": _row(card.row),
        "grant": grant,
        "warn_incomplete": grant and not card.row.complete,
        "title": _("Mark as Verified") if grant else _("Remove Verified"),
        "question": (
            _("The customer can pay later (on delivery or pickup) and gets a confirmation mail.")
            if grant
            else _(
                "The customer loses the Verified badge and cannot pay later until it is given "
                "again. No mail is sent."
            )
        ),
        "button": _("Mark as Verified") if grant else _("Remove Verified"),
        "issued": formage.issue(FORM_SCOPE, f"{user_id}:{action}"),
        "error": error,
        "posted": posted,
        "action_url": reverse(
            "portal:customer_verified", kwargs={"user_id": user_id, "action": action}
        ),
        "back_url": reverse("portal:customer_detail", kwargs={"user_id": user_id}),
    }
    return protect(render(request, "portal/customers/verified.html", context, status=status))


@require_role(Role.OWNER)
@reauthentication_required()
@require_http_methods(["GET", "POST"])
def customer_verified(request: HttpRequest, user_id: int, action: str) -> HttpResponse:
    card = sel.customer_card(user_id, with_reasons=False)
    if card is None or not card.row.active:
        raise Http404("No such customer")
    back = reverse("portal:customer_detail", kwargs={"user_id": user_id})
    grant = action == "grant"
    if grant == card.row.verified:  # already in the state the button asks for
        messages.error(request, _("This is not possible now."))
        return see_other(back)
    if request.method == "GET":
        return _confirm_page(request, card, action)

    form = VerifiedForm(request.POST)
    reason = form.cleaned_data["reason"] if form.is_valid() else ""
    posted = request.POST.get("reason", "").replace("\x00", "")[:2000]
    if not reason:
        return _confirm_page(
            request, card, action, status=422, error=_("Give a reason."), posted=posted
        )
    token = form.cleaned_data["issued"]
    if not formage.is_fresh(FORM_SCOPE, token, f"{user_id}:{action}", request):
        messages.error(request, str(formage.TOO_OLD))
        return see_other(back)
    run = verified.owner_grant_verified if grant else verified.owner_revoke_verified
    try:
        done = run(user_id, actor=present.current_user(request), reason=reason)
    except ValidationFailed as exc:
        if "customer" in exc.errors:
            raise Http404("No such customer") from None
        fail(request, exc)
        return _confirm_page(request, card, action, status=422, posted=posted)
    except OrderError as exc:
        fail(request, exc)
        return see_other(back)
    if done:
        messages.success(
            request, _("The customer is now Verified.") if grant else _("Verified was removed.")
        )
    else:
        messages.info(request, _("Nothing changed."))
    return see_other(back)
