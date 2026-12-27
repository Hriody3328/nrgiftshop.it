"""Shape checks of the page editor (plan-009 slice B). Saving is lenient: every rule (lengths,
address, sanitising, publish requirements) is `apps.content.services.pages`'s; its field messages
go back on these fields (`put_errors`). The form only checks sizes and the FAQ lists."""

from itertools import zip_longest
from typing import Any

from django import forms
from django.http import QueryDict

from apps.content.page_models import Page
from apps.content.page_presenter import PageContent
from apps.content.services.pages import RAW_MAX, FaqInput, PageInput

from .forms_banners import DT_FORMATS, DT_WIDGET

TEXT_FIELDS = ("title_it", "title_en", "meta_it", "meta_en", "body_it", "body_en")
FAQ_FIELDS = ("faq_pos", "faq_q_it", "faq_q_en", "faq_a_it", "faq_a_en")
FAQ_ROWS_MAX = 100  # posted rows, blank ones included; the service holds the real limit
BLANK_ROWS = 2
# the service drops a text over RAW_MAX, so the message has to say the field comes back empty
TOO_LONG = "was too long and was not kept. Paste a shorter text before you save."
_ID = 17
LEAD_GONE = "The image beside the text no longer exists. Choose the image again or leave it empty."


def _number(raw: str) -> int | None:
    return int(raw) if raw.isascii() and raw.isdigit() and len(raw) <= _ID else None


def _lines(raw: str) -> str:
    """Browsers post CRLF; the stored text uses LF, or every save would look like a change."""
    return raw.replace("\r\n", "\n").strip()


def faq_from(data: QueryDict) -> tuple[FaqInput, ...]:
    """The posted rows in the order of their position number; blank rows are dropped."""
    lists = [data.getlist(name)[:FAQ_ROWS_MAX] for name in FAQ_FIELDS]
    rows = []
    for at, (pos, *texts) in enumerate(zip_longest(*lists, fillvalue="")):
        q_it, q_en, a_it, a_en = (_lines(t) for t in texts)
        if q_it or q_en or a_it or a_en:
            number = _number(pos.strip())
            order = (number is None, number or 0, at)
            rows.append((order, FaqInput(q_it=q_it, q_en=q_en, a_it=a_it, a_en=a_en)))
    return tuple(item for _order, item in sorted(rows, key=lambda row: row[0]))


def input_from(data: QueryDict) -> PageInput:
    """The posted editor as the service input; junk is dropped. Also used by the preview."""
    texts = {name: _lines(data.get(name, "")) for name in TEXT_FIELDS}
    return PageInput(
        faq=faq_from(data),
        lead_image_id=_number(data.get("lead_image", "")),
        slug=data.get("slug", "").replace("\x00", "").strip().lower(),
        in_footer=bool(data.get("in_footer")),
        **texts,
    )


def _text(label: str, limit: int, help_text: str = "") -> forms.CharField:
    attrs = {"maxlength": limit, "autocomplete": "off"}
    return forms.CharField(
        required=False, label=label, help_text=help_text, widget=forms.TextInput(attrs)
    )


def _body(lang: str) -> forms.CharField:
    attrs = {"rows": 14, "lang": lang, "class": "pg-text", "maxlength": RAW_MAX}
    return forms.CharField(
        required=False,
        label="Text",
        help_text="Simple HTML: <p>, <h2>, <h3>, <ul>, <ol>, <li>, <strong>, <em>, <a href>, "
        "<blockquote>. Anything else is removed.",
        widget=forms.Textarea(attrs),
    )


class PageForm(forms.Form):
    """The editor of one page (new and edit). The FAQ rows are read from the lists."""

    title_it = _text("Title", 120)
    title_en = _text("Title", 120)
    meta_it = _text("Search description", 160, "Shown in search results, at most 160 characters.")
    meta_en = _text("Search description", 160, "Shown in search results, at most 160 characters.")
    body_it = _body("it")
    body_en = _body("en")
    slug = forms.CharField(
        required=False,
        max_length=200,
        label="Address",
        help_text="Letters a-z, digits and hyphens. It cannot change after the first publish.",
        widget=forms.TextInput(
            attrs={"autocapitalize": "none", "autocomplete": "off", "spellcheck": "false"}
        ),
    )
    in_footer = forms.BooleanField(required=False, label="Show in the footer")
    lead_image = forms.IntegerField(required=False, widget=forms.HiddenInput)
    loaded_at = forms.CharField(required=False, max_length=64, widget=forms.HiddenInput)
    lead_gone = False  # a refused save named a lead image that was deleted

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        lengths = {len(self.data.getlist(name)) for name in FAQ_FIELDS}
        if len(lengths) > 1 or max(lengths) > FAQ_ROWS_MAX:
            self.add_error(None, "The questions did not arrive complete. Reload the page.")
        self._check_lengths()
        return cleaned

    def _check_lengths(self) -> None:
        """Measured as the service does (after `_lines`)."""
        for name in ("body_it", "body_en"):
            if len(_lines(self.data.get(name, ""))) > RAW_MAX:
                self.add_error(name, f"This text {TOO_LONG}")
        for name, language in (("faq_a_it", "Italian"), ("faq_a_en", "English")):
            for n, value in enumerate(self.data.getlist(name)[:FAQ_ROWS_MAX], start=1):  # type: ignore[attr-defined]
                if len(_lines(value)) > RAW_MAX:
                    self.add_error(None, f"The {language} answer of question {n} {TOO_LONG}")

    def to_input(self) -> PageInput:
        return input_from(self.data)  # type: ignore[arg-type]

    def put_errors(self, errors: dict[str, list[str]]) -> None:
        for name, messages in errors.items():
            if name == "lead_image_id":
                self.lead_gone = True
                messages = [LEAD_GONE]
            for message in messages:
                self.add_error(name if name in self.fields else None, message)

    def show(self, content: PageContent) -> None:
        """A refused save re-shows the sanitised text, never what was posted."""
        data = self.data.copy()  # type: ignore[attr-defined]
        for name in TEXT_FIELDS:
            data[name] = getattr(content, name)
        data["lead_image"] = content.lead_image_id or ""  # never a deleted image's id
        self.data = data


class PublishForm(forms.Form):
    effective_from = forms.DateTimeField(
        required=False,
        input_formats=DT_FORMATS,
        label="Effective from",
        help_text="Empty: now, Italian time.",
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format=DT_WIDGET),
    )
    loaded_at = forms.CharField(required=False, max_length=64, widget=forms.HiddenInput)


def faq_rows(content: PageContent) -> list[dict[str, Any]]:
    """The editor rows: the items, then blank rows to add more."""
    rows = [
        {"q_it": i.q_it, "q_en": i.q_en, "a_it": i.a_it, "a_en": i.a_en, "blank": False}
        for i in content.faq
    ]
    rows += [
        {"q_it": "", "q_en": "", "a_it": "", "a_en": "", "blank": True} for _ in range(BLANK_ROWS)
    ]
    return [{**row, "n": n} for n, row in enumerate(rows, start=1)]


def initial_of(page: Page) -> dict[str, Any]:
    initial: dict[str, Any] = {name: getattr(page, name) for name in TEXT_FIELDS}
    initial["slug"] = page.slug
    initial["in_footer"] = page.in_footer
    initial["lead_image"] = page.lead_image_id
    initial["loaded_at"] = page.updated_at.isoformat()
    return initial
