"""plan-007 T01: pure input normalisers."""

import pytest
from django.core.exceptions import ValidationError

from apps.core.validators import clean_line, normalize_cap, normalize_mobile, normalize_province


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("333 1234567", "+393331234567"),
        ("3331234567", "+393331234567"),
        ("+39 333 123 4567", "+393331234567"),
        ("0039 333-123.4567", "+393331234567"),
        ("(333) 1234567", "+393331234567"),
        ("+44 7700 900123", "+447700900123"),
        ("0044 7700 900123", "+447700900123"),
    ],
)
def test_mobile_accepts(raw, expected):
    assert normalize_mobile(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "055 123456",
        "+39 055 123456",
        "abc",
        "333 123",
        "+12",
        "+1234567890123456",
        "12345",
        # Unicode digits are not ASCII digits (fix round 2): Arabic-Indic, full-width
        "3\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669",
        "+39 3\uff11\uff12\uff13\uff14\uff15\uff16\uff17\uff18\uff19",
        "+\u0664\u0664\u0661\u0662\u0663\u0664\u0665\u0666\u0667",
    ],
)
def test_mobile_rejects(raw):
    with pytest.raises(ValidationError) as exc:
        normalize_mobile(raw)
    assert exc.value.code == "mobile"


def test_cap():
    assert normalize_cap(" 50100 ") == "50100"
    for bad in ("5010", "501000", "5010a", ""):
        with pytest.raises(ValidationError):
            normalize_cap(bad)


def test_province():
    assert normalize_province(" fi ") == "FI"
    for bad in ("F", "FIR", "F1", ""):
        with pytest.raises(ValidationError):
            normalize_province(bad)


def test_clean_line():
    assert clean_line("  a   b \n c ", 20) == "a b c"
    with pytest.raises(ValidationError):
        clean_line("a\x00b", 20)
    with pytest.raises(ValidationError):
        clean_line("x" * 11, 10)
    assert clean_line("", 5) == ""
