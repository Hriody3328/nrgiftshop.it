import io
from decimal import Decimal

import pytest

from apps.core import csv_export


@pytest.mark.parametrize("lead", ["=", "+", "-", "@", "\t", "\r"])
def test_formula_characters_are_prefixed(lead):
    assert csv_export.safe_cell(f"{lead}SUM(A1)") == f"'{lead}SUM(A1)"


def test_normal_text_is_untouched():
    assert csv_export.safe_cell("Rosa rossa") == "Rosa rossa"
    assert csv_export.safe_cell("a=b") == "a=b"
    assert csv_export.safe_cell("") == ""


def _render(rows) -> str:
    buf = io.StringIO()
    out = csv_export.writer(buf)
    for row in rows:
        out.writerow(row)
    return buf.getvalue()


def test_italian_excel_format():
    text = _render([["SKU", "Prezzo"], ["A-1", Decimal("1240.5")], ["B-2", None]])
    assert text.startswith("\ufeff")
    lines = text.lstrip("\ufeff").split("\r\n")
    assert lines[0] == "SKU;Prezzo" and lines[1] == "A-1;1240,50" and lines[2] == "B-2;"
    assert text.encode("utf-8")[:3] == b"\xef\xbb\xbf"


def test_cells_with_separator_are_quoted_and_formulas_neutralised():
    text = _render([['=cmd|"x"', "a;b", "+1", True, False, 7]])
    assert text.lstrip("\ufeff").strip() == '"\'=cmd|""x""";"a;b";\'+1;yes;no;7'
