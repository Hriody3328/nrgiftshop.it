"""XLSX writer (plan-025 WP1), read back with openpyxl."""

import io
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from django.utils import translation
from openpyxl import load_workbook

from apps.core.xlsx_export import (
    MONEY_FORMAT,
    Col,
    Info,
    Sheet,
    Table,
    safe_sheet_name,
    workbook_bytes,
)


def _book(*blocks, name="Report"):
    data = workbook_bytes([Sheet(name, blocks)], title="Report title")
    return load_workbook(io.BytesIO(data))


@pytest.mark.parametrize(
    "text",
    [
        "=SUM(A1)",
        "+39 333",
        "-1",
        "@cmd",
        "\tx",
        "\uff1d1+1",
        "\uff0b1",
        "\uff0d1",
        "\uff20x",
        " =1+1",
        "\u3000+1",
        " \t@x",
    ],
)
def test_dangerous_text_stays_a_quoted_string(text):
    cell = _book(Table([Col("Name")], [[text]])).active["A2"]
    assert cell.data_type == "s"
    assert cell.value == text
    assert cell.quotePrefix


def test_plain_text_urls_and_numbers_are_not_converted():
    sheet = _book(Table([Col("A"), Col("B"), Col("C")], [["Ring", "https://x.test", "007"]])).active
    assert [c.value for c in sheet[2]] == ["Ring", "https://x.test", "007"]
    assert not sheet["A2"].quotePrefix
    assert sheet["B2"].hyperlink is None


def test_long_text_is_cut():
    sheet = _book(Table([Col("A")], [["x" * 40000]])).active
    assert len(sheet["A2"].value) == 32767


def test_typed_cells():
    cols = [
        Col("Money", "money"),
        Col("Qty", "int"),
        Col("Day", "date"),
        Col("At", "datetime"),
        Col("Flag", "bool"),
        Col("Empty", "money"),
    ]
    moment = datetime(2026, 7, 1, 22, 30, tzinfo=UTC)  # 00:30 on the 2nd in Rome
    row = [Decimal("-1240.50"), 3, date(2026, 7, 1), moment, False, None]
    with translation.override("en"):
        sheet = _book(Table(cols, [row])).active
    money, qty, day, at, flag, empty = sheet[2]
    assert money.data_type == "n" and money.value == -1240.5
    assert money.number_format == MONEY_FORMAT == "€#,##0.00;-€#,##0.00"
    assert qty.value == 3
    assert day.is_date and day.value == datetime(2026, 7, 1)
    assert day.number_format == "dd/mm/yyyy"
    assert at.is_date and at.value == datetime(2026, 7, 2, 0, 30)
    assert flag.value == "No"
    assert empty.value is None


def test_header_freeze_total_and_widths():
    table = Table(
        [Col("Item", width=30), Col("Total", "money", width=12)],
        [["Ring", Decimal("10")], ["Box", Decimal("2")]],
        total=["Total", Decimal("12")],
    )
    sheet = _book(table).active
    assert sheet["A1"].font.bold and sheet["A1"].border.bottom.style
    assert sheet.freeze_panes == "A2"
    assert sheet.auto_filter.ref == "A1:B3"  # the total row is outside the filter
    assert sheet["A4"].value == "Total" and sheet["B4"].font.bold
    assert sheet.column_dimensions["A"].width == pytest.approx(30, abs=1)


def test_info_blocks_and_one_filter_and_freeze_per_sheet():
    info = Info([("Order", "NR-1"), ("Date", date(2026, 1, 2)), ("Paid", True)])
    first = Table([Col("A")], [["a"]])
    second = Table([Col("B")], [["b"]])
    with translation.override("en"):  # the portal language (D0012)
        sheet = _book(info, first, second).active
    assert sheet["A1"].value == "Order" and sheet["A1"].font.bold
    assert sheet["B2"].is_date
    assert sheet["B3"].value == "Yes"
    assert sheet["A4"].value is None  # blank row between blocks
    assert sheet["A5"].value == "A"
    assert sheet["A8"].value == "B"
    assert sheet.auto_filter.ref == "A5:A6"
    assert sheet.freeze_panes == "A6"


def test_a_table_can_opt_out_of_freeze_and_filter():
    sheet = _book(Table([Col("A")], [], freeze=False, autofilter=False)).active
    assert sheet.freeze_panes is None
    assert sheet.auto_filter.ref is None


def test_document_properties_name_the_shop_only():
    workbook = _book(Table([Col("A")], []))
    assert workbook.properties.title == "Report title"
    assert workbook.properties.creator == "NR Gift Shop"


@pytest.mark.parametrize(
    ("raw", "safe"),
    [
        ("Packing slip NR-2026-000021", "Packing slip NR-2026-000021"),
        ("a[b]c:d*e?f/g\\h", "a b c d e f g h"),
        ("x" * 40, "x" * 31),
        ("'quoted'", "quoted"),
        ("History", "History_"),
        ("///", "Sheet"),
    ],
)
def test_safe_sheet_name(raw, safe):
    assert safe_sheet_name(raw) == safe
    assert _book(Table([Col("A")], []), name=raw).sheetnames == [safe]


def test_text_in_a_money_or_int_column_is_written_as_text_not_a_500():
    cols = [Col("Total", "money"), Col("Count", "int")]
    sheet = _book(Table(cols, [["", "n/a"], [Decimal("2.50"), 3]], total=["=x", ""])).active
    assert sheet["A2"].value is None and sheet["B2"].value == "n/a"
    assert sheet["A3"].value == 2.5 and sheet["B3"].value == 3
    assert sheet["A4"].value == "=x" and sheet["A4"].data_type == "s" and sheet["A4"].quotePrefix
