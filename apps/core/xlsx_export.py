"""XLSX writer for the reports (plan-025): typed cells, and text that is never a formula."""

import io
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

import xlsxwriter
from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext as _

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
AUTHOR = "NR Gift Shop"
MAX_CELL_CHARS = 32767
MONEY_FORMAT = "€#,##0.00;-€#,##0.00"  # symbol first, English digits (owner rule)
DATE_FORMAT = "dd/mm/yyyy"
DATETIME_FORMAT = "dd/mm/yyyy hh:mm"
# Leading characters a spreadsheet may read as a formula (also after a later re-save as text),
# including the full-width forms.
_DANGEROUS = ("=", "+", "-", "@", "\t", "\r", "\n", "\uff1d", "\uff0b", "\uff0d", "\uff20")
_BAD_SHEET_CHARS = re.compile(r"[\[\]:*?/\\\x00-\x1f]")

# The look shared with the PDF (static/portal/css/report-doc.css).
RED, GOLD, INK, MUTED = "#861016", "#B8913A", "#1C1B1A", "#6F6B66"
LINE, ZEBRA, TINT = "#E4DFD8", "#FBF9F6", "#F3EEE6"
_TONES: dict[str, dict[str, Any]] = {
    "in": {"font_color": "#1F7A4D", "bold": True},
    "out": {"font_color": "#B3261E", "bold": True},
    "strong": {"bold": True},
    "muted": {"font_color": MUTED},
}
_BUTTON = 5  # characters a heading leaves free for the filter button
_LOGO = "static/portal/img/report-logo.png"

Kind = Literal["text", "int", "money", "date", "datetime", "bool"]
Tone = Literal["", "in", "out", "strong", "muted"]


@dataclass(frozen=True)
class Col:
    header: str
    kind: Kind = "text"
    width: int = 14
    tone: Tone = ""


@dataclass(frozen=True)
class Info:
    """Label and value rows; each value's kind comes from its type."""

    rows: Sequence[tuple[str, Any]]


@dataclass(frozen=True)
class Head:
    """The top of a designed report: title, one line about what was asked, and the key figures
    side by side. Few rows on purpose: they stay on screen with the frozen table header."""

    title: str
    line: str
    figures: Sequence[tuple[str, int, Tone]] = ()


@dataclass(frozen=True)
class Table:
    cols: Sequence[Col]
    rows: Sequence[Sequence[Any]]
    total: Sequence[Any] | None = None
    freeze: bool = True
    autofilter: bool = True


@dataclass(frozen=True)
class Sheet:
    name: str
    blocks: Sequence[Head | Info | Table]
    landscape: bool = False


def safe_sheet_name(name: str) -> str:
    """At most 31 characters, none of `[]:*?/\\`, no apostrophe at either end."""
    cleaned = _BAD_SHEET_CHARS.sub(" ", name).strip(" '")[:31].rstrip(" '")
    if cleaned.lower() == "history":  # reserved by Excel
        cleaned += "_"
    return cleaned or "Sheet"


def _kind_of(value: Any) -> Kind:
    if isinstance(value, bool):  # before int
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, Decimal):
        return "money"
    if isinstance(value, datetime):  # before date
        return "datetime"
    if isinstance(value, date):
        return "date"
    return "text"


def _local_naive(value: datetime) -> datetime:
    """Excel has no time zones: the shop's local wall time."""
    if timezone.is_aware(value):
        value = timezone.localtime(value)
    return value.replace(tzinfo=None)


class _Writer:
    def __init__(self, workbook: Any) -> None:
        self.workbook = workbook
        self._formats: dict[tuple[tuple[str, Any], ...], Any] = {}

    def fmt(self, **props: Any) -> Any:
        key = tuple(sorted(props.items()))
        if key not in self._formats:
            self._formats[key] = self.workbook.add_format(props)
        return self._formats[key]

    def text(self, sheet: Any, row: int, col: int, value: str, **props: Any) -> None:
        value = value[:MAX_CELL_CHARS]
        # Also after leading spaces: some programs trim them before they read the cell.
        if value.startswith(_DANGEROUS) or value.lstrip().startswith(_DANGEROUS):
            props["quote_prefix"] = True
        sheet.write_string(row, col, value, self.fmt(**props))

    def cell(self, sheet: Any, row: int, col: int, value: Any, kind: Kind, **props: Any) -> None:
        number = isinstance(value, int | float | Decimal) and not isinstance(value, bool)
        if value is None or (kind in ("money", "int") and value == ""):
            sheet.write_blank(row, col, None, self.fmt(**props))
        elif kind == "money" and number:
            sheet.write_number(row, col, float(value), self.fmt(num_format=MONEY_FORMAT, **props))
        elif kind == "int" and number:
            sheet.write_number(row, col, int(value), self.fmt(**props))
        elif kind == "bool":
            self.text(sheet, row, col, _("Yes") if value else _("No"), **props)
        elif kind in ("date", "datetime") and isinstance(value, date):
            if isinstance(value, datetime):
                value = _local_naive(value)
                if kind == "date":
                    value = value.date()
            pattern = DATE_FORMAT if kind == "date" else DATETIME_FORMAT
            sheet.write_datetime(row, col, value, self.fmt(num_format=pattern, **props))
        else:  # text, and e.g. "" in a date or money column of a total row
            self.text(sheet, row, col, str(value), **props)

    def info(self, sheet: Any, row: int, block: Info) -> int:
        for label, value in block.rows:
            self.text(sheet, row, 0, label, bold=True)
            self.cell(sheet, row, 1, value, _kind_of(value))
            row += 1
        return row

    def head(self, sheet: Any, row: int, block: Head, width: int) -> int:
        """Title and line beside the logo, then the figures: a label row and a value row."""
        band = {"bottom": 2, "bottom_color": RED}
        for index in range(max(width, 1)):
            sheet.write_blank(row + 1, index, None, self.fmt(**band))
        big = {"bold": True, "font_size": 18, "font_color": RED, "valign": "bottom", "indent": 7}
        self.text(sheet, row, 0, block.title, **big)
        small = {"font_color": MUTED, "font_size": 10, "valign": "top", "indent": 7, **band}
        self.text(sheet, row + 1, 0, block.line, **small)
        sheet.set_row(row, 27)
        sheet.set_row(row + 1, 21)
        logo = settings.BASE_DIR / _LOGO
        if logo.is_file():
            place = {"x_offset": 4, "y_offset": 6, "x_scale": 0.42, "y_scale": 0.42}
            sheet.insert_image(row, 0, str(logo), {**place, "description": AUTHOR})
        row += 2
        if not block.figures:
            return row
        label = {"font_size": 9, "font_color": MUTED, "bg_color": TINT, "align": "center"}
        value = {"font_size": 16, "bold": True, "bg_color": TINT, "align": "center"}
        sheet.set_row(row, 6)
        for index, (name, number, tone) in enumerate(block.figures):
            side = {"left": 1, "right": 1, "left_color": "#FFFFFF", "right_color": "#FFFFFF"}
            self.text(sheet, row + 1, index, name, valign="bottom", **label, **side)
            props = {**value, "font_color": INK, **side, **_TONES.get(tone, {})}
            self.cell(sheet, row + 2, index, number, "int", valign="top", **props)
        sheet.set_row(row + 1, 18)
        sheet.set_row(row + 2, 25)
        return row + 3


def _set_widths(sheet: Any, blocks: Sequence[Head | Info | Table]) -> None:
    widths: dict[int, int] = {}
    for block in blocks:
        if isinstance(block, Table):
            for index, col in enumerate(block.cols):
                word = max(map(len, col.header.split()), default=0)
                widths[index] = max(widths.get(index, 0), col.width, word + _BUTTON)
    if any(isinstance(block, Info) for block in blocks):
        widths[0] = max(widths.get(0, 0), 18)
        widths[1] = max(widths.get(1, 0), 24)
    for index, width in widths.items():
        sheet.set_column(index, index, width)


def _print_setup(sheet: Any, landscape: bool) -> None:
    """A4, all columns on one page, page numbers."""
    if landscape:
        sheet.set_landscape()
    sheet.set_paper(9)
    sheet.fit_to_pages(1, 0)
    sheet.set_margins(left=0.4, right=0.4, top=0.5, bottom=0.6)
    sheet.set_footer("&L&8&K6F6B66" + AUTHOR + "&R&8&K6F6B66&P / &N")
    sheet.hide_gridlines(2)


_HEADER = {
    "bold": True,
    "font_color": "#FFFFFF",
    "bg_color": RED,
    "valign": "vcenter",
    "bottom": 1,
    "text_wrap": True,
}


def _header_align(kind: Kind) -> dict[str, Any]:
    """Numbers sit on the right; the indent keeps the name clear of the filter button."""
    return {"align": "right", "indent": 2} if kind in ("int", "money") else {}


def _cell_align(kind: Kind) -> dict[str, Any]:
    """Excel puts dates on the right; under a left-hand heading they belong on the left."""
    return {"align": "left"} if kind in ("date", "datetime") else {}


def _write_sheet(writer: _Writer, sheet: Any, blocks: Sequence[Head | Info | Table]) -> None:
    _set_widths(sheet, blocks)
    row = 0
    frozen = filtered = False
    for number, block in enumerate(blocks):
        if number:
            row += 1  # a blank row between blocks
        if isinstance(block, Info):
            row = writer.info(sheet, row, block)
            continue
        if isinstance(block, Head):
            columns = max((len(b.cols) for b in blocks if isinstance(b, Table)), default=1)
            row = writer.head(sheet, row, block, columns)
            continue
        header = row
        for index, col in enumerate(block.cols):
            writer.text(sheet, header, index, col.header, **_HEADER, **_header_align(col.kind))
        wraps = any(len(col.header) + _BUTTON > col.width for col in block.cols)
        sheet.set_row(header, 32 if wraps else 22)
        if header:
            sheet.repeat_rows(header)
        for number_, values in enumerate(block.rows):
            row += 1
            look: dict[str, Any] = {"bottom": 1, "bottom_color": LINE, "valign": "top"}
            if number_ % 2:
                look["bg_color"] = ZEBRA
            for index, (col, value) in enumerate(zip(block.cols, values, strict=True)):
                props = {**look, **_cell_align(col.kind), **_TONES.get(col.tone, {})}
                writer.cell(sheet, row, index, value, col.kind, **props)
        # A worksheet has one autofilter and one frozen pane: the first table that asks gets it.
        if block.autofilter and not filtered and block.cols:
            sheet.autofilter(header, 0, row, len(block.cols) - 1)
            filtered = True
        if block.freeze and not frozen:
            sheet.freeze_panes(header + 1, 0)
            frozen = True
        if block.total is not None:
            row += 1
            for index, (col, value) in enumerate(zip(block.cols, block.total, strict=True)):
                sums = {"bold": True, "bg_color": TINT, "top": 1, "top_color": RED}
                writer.cell(sheet, row, index, value, col.kind, **sums)
        row += 1


def workbook_bytes(sheets: Sequence[Sheet], *, title: str) -> bytes:
    buffer = io.BytesIO()
    workbook = xlsxwriter.Workbook(
        buffer,
        {
            "in_memory": True,
            "strings_to_formulas": False,
            "strings_to_urls": False,
            "strings_to_numbers": False,
        },
    )
    # Never a user's name in the file's metadata.
    workbook.set_properties({"title": title, "author": AUTHOR})
    writer = _Writer(workbook)
    for sheet in sheets:
        page = workbook.add_worksheet(safe_sheet_name(sheet.name))
        _print_setup(page, sheet.landscape)
        _write_sheet(writer, page, sheet.blocks)
    workbook.close()
    return buffer.getvalue()
