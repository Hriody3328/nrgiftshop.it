"""The suggested starter texts are canonical and use only known live fields."""

import json
from pathlib import Path

import pytest

from apps.content import live_fields
from apps.content.page_html import MINI, sanitize

STARTERS = Path(__file__).resolve().parents[1] / "starters"
KEYS = ("privacy", "cookie", "terms", "returns", "shipping", "faq", "about", "corporate")
LEGAL = ("privacy", "cookie", "terms", "returns")
NOTE = {
    "en": "<blockquote><p>DRAFT – check this text with your consultant or lawyer, "  # noqa: RUF001
    "then delete this note.</p></blockquote>\n",
    "it": "<blockquote><p>BOZZA – fai controllare questo testo dal tuo consulente o avvocato, "  # noqa: RUF001
    "poi cancella questa nota.</p></blockquote>\n",
}


def read(key: str, lang: str) -> str:
    return (STARTERS / f"{key}.{lang}.html").read_text(encoding="utf-8")


@pytest.mark.parametrize("lang", ["it", "en"])
@pytest.mark.parametrize("key", KEYS)
def test_starter_is_canonical(key, lang):
    text = read(key, lang)
    cleaned = sanitize(text)
    assert cleaned.html == text
    assert cleaned.problems == ()
    assert live_fields.unknown(text) == []
    assert text.startswith(NOTE[lang]) is (key in LEGAL)


def test_faq_items():
    items = json.loads((STARTERS / "faq.json").read_text(encoding="utf-8"))
    assert 6 <= len(items) <= 8
    for item in items:
        assert set(item) == {"q_it", "q_en", "a_it", "a_en"}
        assert item["q_it"] and item["q_en"]
        for answer in (item["a_it"], item["a_en"]):
            cleaned = sanitize(answer, profile=MINI)
            assert cleaned.html == f"{answer}\n"
            assert cleaned.problems == ()
            assert live_fields.unknown(answer) == []
