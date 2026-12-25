"""XLSX writer for the reports (plan-025): typed cells, and text that is never a formula."""

import io
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

import xlsxwriter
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

Kind = Literal["text", "int", "money", "date", "datetime", "bool"]


@dataclass(frozen=True)
class Col:
    header: str
    kind: Kind = "text"
    width: int = 14


@dataclass(frozen=True)
class Info:
    """Label and value rows; each value's kind comes from its type."""

    rows: Sequence[tuple[str, Any]]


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
    blocks: Sequence[Info | Table]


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


def _set_widths(sheet: Any, blocks: Sequence[Info | Table]) -> None:
    widths: dict[int, int] = {}
    for block in blocks:
        if isinstance(block, Table):
            for index, col in enumerate(block.cols):
                widths[index] = max(widths.get(index, 0), col.width)
    if any(isinstance(block, Info) for block in blocks):
        widths[0] = max(widths.get(0, 0), 18)
        widths[1] = max(widths.get(1, 0), 24)
    for index, width in widths.items():
        sheet.set_column(index, index, width)


def _write_sheet(writer: _Writer, sheet: Any, blocks: Sequence[Info | Table]) -> None:
    _set_widths(sheet, blocks)
    row = 0
    frozen = filtered = False
    for number, block in enumerate(blocks):
        if number:
            row += 1  # a blank row between blocks
        if isinstance(block, Info):
            row = writer.info(sheet, row, block)
            continue
        header = row
        for index, col in enumerate(block.cols):
            writer.text(sheet, header, index, col.header, bold=True, bottom=1)
        for values in block.rows:
            row += 1
            for index, (col, value) in enumerate(zip(block.cols, values, strict=True)):
                writer.cell(sheet, row, index, value, col.kind)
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
                writer.cell(sheet, row, index, value, col.kind, bold=True)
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
        _write_sheet(writer, workbook.add_worksheet(safe_sheet_name(sheet.name)), sheet.blocks)
    workbook.close()
    return buffer.getvalue()
