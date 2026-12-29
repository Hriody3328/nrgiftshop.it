"""Users screens (owner only, plan-017 Build B): list, add staff, edit, role, active, reset link.

Thin: forms check shape, `apps.accounts` team services own the rules, the locks and the audit
rows. Every route is `require_role(OWNER)` -> method check -> allauth re-authentication
(`allow_get=True`: only POSTs ask for the password). All writes are full-page posts with an
explicit form action, so the replay after the password prompt lands on the same URL (A14)."""

from collections.abc import Callable
from typing import Any

from allauth.account.decorators import reauthentication_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts import selectors, services
from apps.accounts.language import STAFF_LANGUAGE
from apps.accounts.models import Role, User
from apps.accounts.permissions import require_role
from apps.accounts.services import (
    InvalidUserInputError,
    MailNotSentError,
    NotAllowedError,
    StaleUserError,
    TeamError,
    UserNotFoundError,
)

from .. import menu
from ..dialogs import go_to, in_modal
from ..password_step import password_first
from ..stock.forms import clean_q
from ..stock.pager import numbered_pager, query_string
from ..stock.views_purchases import _with_query
from . import texts
from .forms import EditUserForm, NewStaffForm

REAUTH_STATE_KEY = "account_reauthentication_state"
TAB_KEYS = ("settings-shop", "settings-shipping", "settings-payments", "users")
PAGE_SIZE = 50
# the list's filter cards: (show, label, icon); "" is All
USER_CHIPS = (
    ("", gettext_lazy("All"), "layers"),
    ("owner", gettext_lazy("Owners"), "user-shield"),
    ("staff", gettext_lazy("Staff"), "users"),
    ("inactive", gettext_lazy("Inactive"), "lock"),
)


def _owner_get(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    return require_role(Role.OWNER)(require_GET(view))


def _owner_write(
    *methods: str,
) -> Callable[[Callable[..., HttpResponse]], Callable[..., HttpResponse]]:
    """Owner only -> method check -> re-authentication on POST (GET passes)."""

    def decorator(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
        guarded = reauthentication_required(allow_get=True)(view)
        method = require_POST if methods == ("POST",) else require_http_methods(list(methods))
        return require_role(Role.OWNER)(method(guarded))

    return decorator


def _owner_dialog(
    *methods: str,
) -> Callable[[Callable[..., HttpResponse]], Callable[..., HttpResponse]]:
    """Owner only -> method check -> the password on POST; the page also opens in the dialog
    (`?modal=1`, owner 2026-12-29), where the password is asked inside the dialog."""

    def decorator(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
        guarded = password_first(view, allow_get=True)
        return require_role(Role.OWNER)(require_http_methods(list(methods))(guarded))

    return decorator


def _done(request: HttpRequest, target: User) -> HttpResponse:
    """Back to the user's page: from the dialog without a reload, else a redirect."""
    url = reverse("portal:user_edit", kwargs={"user_id": target.pk})
    return go_to(url) if in_modal(request) else redirect(url)


# what each kind of change looks like in the user's history timeline (products/_timeline.html)
HISTORY_LOOK = {
    "user.staff_created": ("plus", "new"),
    "user.role_changed": ("user-shield", "price"),
    "user.deactivated": ("lock", "gone"),
    "user.reactivated": ("check", "on"),
    "user.profile_updated": ("pencil", "edit"),
}


def _history_entries(target: User) -> list[dict[str, Any]]:
    entries = []
    for e in selectors.user_history(target.pk, changes_only=True):
        lines = texts.history_lines(e) or [_("Changed")]
        icon, tone = HISTORY_LOOK.get(e.action, ("history", "edit"))
        who = (e.actor.full_name or e.actor.email) if e.actor else _("System")
        entries.append(
            {
                "at": e.at,
                "title": lines[0],
                "fields": lines[1:],
                "who": who,
                "icon": icon,
                "tone": tone,
            }
        )
    return entries


def _forget_replay(request: HttpRequest) -> None:
    """A page that was only looked at must not keep an older POST for replay after re-auth."""
    request.session.pop(REAUTH_STATE_KEY, None)


def _tabs() -> list[dict[str, Any]]:
    items = {i.key: i for i in menu.all_items()}
    return [
        {
            "label": items[k].label,
            "url": items[k].url,
            "icon": items[k].icon_name,
            "on": k == "users",
        }
        for k in TAB_KEYS
    ]


def _actor(request: HttpRequest) -> User:
    return request.user  # type: ignore[return-value]


def _member(user_id: int) -> User:
    target = selectors.team_member(user_id)
    if target is None:
        raise Http404("No such user")
    return target


def _reason(exc: TeamError) -> str:
    """Message of a service error for the page; 403 and 404 never reach the page."""
    if isinstance(exc, NotAllowedError):
        raise PermissionDenied from exc
    if isinstance(exc, UserNotFoundError):
        raise Http404 from exc
    return texts.translate(str(exc))


def _initials(user: User) -> str:
    words = (user.full_name or user.email).replace("@", " ").split()
    letters = "".join(w[0] for w in words[:2]) or "?"
    return letters.upper()


def _block_reason(request: HttpRequest, target: User, *, changes_owner: bool = True) -> str:
    """Why the owner cannot change this user's role or deactivate them ('' = allowed)."""
    if target.pk == request.user.pk:
        return _("This is you: you cannot change your own role or deactivate yourself.")
    if (
        changes_owner
        and target.role == Role.OWNER
        and target.is_active
        and selectors.active_owner_count() <= 1
    ):
        return _("The only active owner: make someone else an owner first.")
    return ""


# ---- list ------------------------------------------------------------------
@_owner_get
def user_list(request: HttpRequest) -> HttpResponse:
    _forget_replay(request)
    q = clean_q(request.GET.get("q"))
    show = request.GET.get("show", "")
    if show not in selectors.TEAM_SHOWS:
        show = ""
    page = Paginator(selectors.team_list(q, show), PAGE_SIZE).get_page(request.GET.get("page"))
    rows = [
        {"user": u, "initials": _initials(u), "is_you": u.pk == request.user.pk}
        for u in page.object_list
    ]
    list_url = reverse("portal:users")
    base = {"q": q, "show": show}

    def link(number: int | None) -> str:
        return f"{list_url}?{query_string(base, page=number)}"

    counts = selectors.team_counts(q)
    chips = [
        {
            "key": value or "all",
            "label": label,
            "icon": icon,
            "count": counts.get(value or "all", 0),
            "url": _with_query(list_url, query_string(base, show=value)),
            "on": show == value,
        }
        for value, label, icon in USER_CHIPS
    ]
    return render(
        request,
        "portal/users/list.html",
        {
            "rows": rows,
            "page": page,
            # no rows-per-page menu: a shop has a handful of users, and every form on these pages
            # posts to a /portal/users/ URL (the re-authentication replay, A14)
            "pager": numbered_pager(page, link, key="", per_page=PAGE_SIZE, next_url=link(None)),
            "list_url": list_url,
            "q": q,
            "show": show,
            "chips": chips,
            "has_filters": bool(q or show),
            "only_owner": counts["all"] == 1 and not q,
            "tabs": _tabs(),
        },
    )


# ---- new staff -------------------------------------------------------------
def _form_errors(form: Any, errors: dict[str, str]) -> list[str]:
    """Put service errors next to their fields; the rest become banner lines."""
    lines: list[str] = []
    for key, message in errors.items():
        text = texts.translate(message)
        if key in form.fields:
            form.add_error(key, text)
        else:
            lines.append(text)
    return lines


@_owner_write("GET", "POST")
def user_new(request: HttpRequest) -> HttpResponse:
    template = "portal/users/form.html"

    def ctx(form: NewStaffForm, **extra: Any) -> dict[str, Any]:
        return {
            "is_new": True,
            "form": form,
            "form_action": reverse("portal:user_new"),
            "back_url": reverse("portal:users"),
            "tabs": _tabs(),
            "error_lines": [],
            **extra,
        }

    if request.method != "POST":
        _forget_replay(request)
        return render(request, template, ctx(NewStaffForm()))
    form = NewStaffForm(request.POST)
    if not form.is_valid():
        return render(request, template, ctx(form), status=422)
    data = form.cleaned_data
    try:
        user = services.add_staff(
            actor=_actor(request),
            email=data["email"],
            full_name=data["full_name"],
            language=STAFF_LANGUAGE,
            username=data["username"],
        )
    except MailNotSentError as exc:
        messages.warning(
            request,
            _(
                "The staff user was added, but the invite email could not be sent. "
                "Open the user and use “Send password reset link” to try again."
            ),
        )
        return (
            redirect("portal:user_edit", user_id=exc.user.pk)
            if exc.user
            else redirect("portal:users")
        )
    except InvalidUserInputError as exc:
        lines = _form_errors(form, exc.errors)
        return render(request, template, ctx(form, error_lines=lines), status=422)
    except TeamError as exc:
        text = _reason(exc)
        return render(request, template, ctx(form, error_lines=[text]), status=exc.status)
    messages.success(request, _("Staff user added. An invite link was emailed."))
    return redirect("portal:user_edit", user_id=user.pk)


# ---- edit ------------------------------------------------------------------
def _edit_context(
    request: HttpRequest, target: User, form: EditUserForm, **extra: Any
) -> dict[str, Any]:
    is_self = target.pk == request.user.pk
    block = _block_reason(request, target)
    return {
        "is_new": False,
        "target": target,
        "form": form,
        "form_action": reverse("portal:user_edit", kwargs={"user_id": target.pk}),
        "back_url": reverse("portal:users"),
        "tabs": _tabs(),
        "is_self": is_self,
        "block_reason": block,
        "initials": _initials(target),
        "entries": _history_entries(target),
        "empty_text": _("No changes yet."),
        "error_lines": [],
        "stale": False,
        **extra,
    }


def _edit_form(target: User, data: Any = None) -> EditUserForm:
    initial = {
        "full_name": target.full_name,
        "username": target.username or "",
        "email": target.email,
        "token": selectors.user_edit_token(target),
    }
    return EditUserForm(
        data, initial=initial, target=target, email_editable=target.role == Role.STAFF
    )


def _render_edit(
    request: HttpRequest,
    target: User,
    form: EditUserForm | None = None,
    *,
    status: int = 200,
    **extra: Any,
) -> HttpResponse:
    return render(
        request,
        "portal/users/form.html",
        _edit_context(request, target, form or _edit_form(target), **extra),
        status=status,
    )


@_owner_write("GET", "POST")
def user_edit(request: HttpRequest, user_id: int) -> HttpResponse:
    target = _member(user_id)
    if request.method != "POST":
        _forget_replay(request)
        return _render_edit(request, target)
    form = _edit_form(target, request.POST)
    if not form.is_valid():
        return _render_edit(request, target, form, status=422)
    try:
        changed = services.update_user(target, actor=_actor(request), **form.service_kwargs())
    except StaleUserError:
        return _render_edit(request, target, form, status=409, stale=True)
    except InvalidUserInputError as exc:
        lines = _form_errors(form, exc.errors)
        return _render_edit(request, target, form, status=422, error_lines=lines)
    except TeamError as exc:
        return _render_edit(request, target, form, status=exc.status, error_lines=[_reason(exc)])
    messages.success(request, _("Saved.") if changed else _("Nothing changed."))
    return redirect("portal:user_edit", user_id=target.pk)


@_owner_write("POST")
def user_reset_password(request: HttpRequest, user_id: int) -> HttpResponse:
    target = _member(user_id)
    try:
        services.send_password_reset_link(target, actor=_actor(request))
    except MailNotSentError:
        messages.warning(
            request, _("The link could not be sent. Check the email address and try again.")
        )
    except TeamError as exc:
        return _render_edit(request, target, status=exc.status, error_lines=[_reason(exc)])
    else:
        messages.success(request, _("Password link sent."))
    return redirect("portal:user_edit", user_id=target.pk)


# ---- role / active (confirm pages) -----------------------------------------
def _confirm(
    request: HttpRequest,
    target: User,
    *,
    kind: str,
    block: str = "",
    status: int = 200,
    error_lines: list[str] | None = None,
    **extra: Any,
) -> HttpResponse:
    template = (
        "portal/users/_confirm_modal.html" if in_modal(request) else "portal/users/confirm.html"
    )
    return render(
        request,
        template,
        {
            "target": target,
            "kind": kind,
            "block_reason": block,
            "error_lines": error_lines or [],
            "back_url": reverse("portal:user_edit", kwargs={"user_id": target.pk}),
            "tabs": _tabs(),
            **extra,
        },
        status=status,
    )


def _role_context(target: User) -> dict[str, Any]:
    promote = target.role != Role.OWNER
    return {
        "promote": promote,
        "to_role": Role.OWNER if promote else Role.STAFF,
        "form_action": reverse("portal:user_role", kwargs={"user_id": target.pk}),
    }


@_owner_dialog("GET", "POST")
def user_role(request: HttpRequest, user_id: int) -> HttpResponse:
    target = _member(user_id)
    extra = _role_context(target)
    block = _block_reason(request, target, changes_owner=not extra["promote"])
    if request.method != "POST":
        _forget_replay(request)
        return _confirm(request, target, kind="role", block=block, **extra)
    role = request.POST.get("role", "")
    if role == Role.OWNER and target.role != Role.OWNER and request.POST.get("confirm") != "1":
        lines = [_("Tick the box to confirm.")]
        return _confirm(request, target, kind="role", status=422, error_lines=lines, **extra)
    try:
        changed = services.change_role(target, role, actor=_actor(request))
    except InvalidUserInputError as exc:
        lines = [texts.translate(m) for m in exc.errors.values()]
        return _confirm(request, target, kind="role", status=422, error_lines=lines, **extra)
    except TeamError as exc:
        return _confirm(
            request, target, kind="role", status=exc.status, error_lines=[_reason(exc)], **extra
        )
    if changed:
        messages.success(
            request, _("Now an owner.") if role == Role.OWNER else _("Now a staff member.")
        )
    else:
        messages.success(request, _("Nothing changed."))
    return _done(request, target)


@_owner_dialog("GET", "POST")
def user_active(request: HttpRequest, user_id: int) -> HttpResponse:
    target = _member(user_id)
    extra = {
        "deactivate": target.is_active,
        "form_action": reverse("portal:user_active", kwargs={"user_id": target.pk}),
    }
    if request.method != "POST":
        _forget_replay(request)
        block = _block_reason(request, target) if target.is_active else ""
        return _confirm(request, target, kind="active", block=block, **extra)
    value = request.POST.get("active", "")
    if value not in ("0", "1"):
        return _confirm(
            request, target, kind="active", status=422, error_lines=[_("Unknown action.")], **extra
        )
    try:
        changed = services.set_active(target, value == "1", actor=_actor(request))
    except MailNotSentError:
        messages.warning(
            request,
            _(
                "Reactivated, but the email with the link could not be sent. "
                "Use “Send password reset link” to try again."
            ),
        )
        return _done(request, target)
    except TeamError as exc:
        return _confirm(
            request, target, kind="active", status=exc.status, error_lines=[_reason(exc)], **extra
        )
    if not changed:
        messages.success(request, _("Nothing changed."))
    elif value == "1":
        messages.success(request, _("Reactivated. A link to set a new password was emailed."))
    else:
        messages.success(request, _("Deactivated."))
    return _done(request, target)
