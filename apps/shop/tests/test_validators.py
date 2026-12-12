"""T4 P.IVA, T5 parse_caps, T13 phone normalisation."""

import pytest

from apps.shop.validators import normalize_phone, normalize_vat_number, parse_caps


def test_t4_valid_and_normalised():
    assert normalize_vat_number("12345678903") == "12345678903"
    assert normalize_vat_number("IT 123 456 789 03") == "12345678903"
    assert normalize_vat_number("") == ""
    assert normalize_vat_number("  ") == ""


@pytest.mark.parametrize(
    "bad", ["12345678901", "00000000000", "1234567890", "ABCDEFGHIJK", "123456789033"]
)
def test_t4_invalid(bad):
    with pytest.raises(ValueError):
        normalize_vat_number(bad)


def test_t5_parse_caps_separators_dedupe_sort():
    assert parse_caps("50100, 50019;50100\n 50122\t50019") == ["50019", "50100", "50122"]
    assert parse_caps("") == []


@pytest.mark.parametrize("bad", ["5010", "50100 abcde", "501000", "50100,x"])
def test_t5_parse_caps_rejects_bad_tokens(bad):
    with pytest.raises(ValueError):
        parse_caps(bad)


def test_t5_parse_caps_limit():
    many = " ".join(f"{n:05d}" for n in range(501))
    with pytest.raises(ValueError):
        parse_caps(many)
    assert len(parse_caps(many, limit=501)) == 501


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("055 123456", "055123456"),
        ("+39 (055) 12-34.56", "+39055123456"),
        ("0039 055 123456", "+39055123456"),
        ("", ""),
    ],
)
def test_t13_phone(raw, expected):
    assert normalize_phone(raw) == expected


@pytest.mark.parametrize("bad", ["12", "abc", "1234567890123456"])
def test_t13_phone_invalid(bad):
    with pytest.raises(ValueError):
        normalize_phone(bad)
