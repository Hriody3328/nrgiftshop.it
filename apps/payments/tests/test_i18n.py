"""Every plan-006 message has an Italian translation: `gettext_noop` ids under apps/payments and
the plain `{% translate %}` / `{% blocktranslate %}` ids of the plan-006 templates."""

import ast
import re
from pathlib import Path

import pytest
from django.utils import translation

APP = Path(__file__).resolve().parents[1]
ROOT = APP.parents[1]
TEMPLATES = ROOT / "templates"
TEMPLATE_GLOBS = (
    "storefront/payments/*.html",
    "storefront/checkout/done_waiting.html",
    "storefront/orders/_pay_slot.html",
    "portal/payments/*.html",
)
TRANSLATE = re.compile(
    r"""\{%\s*(?:translate|trans)\s+(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')"""
)
BLOCK = re.compile(r"\{%\s*blocktranslate\b([^%]*)%\}(.*?)\{%\s*endblocktranslate\s*%\}", re.S)
VARIABLE = re.compile(r"\{\{\s*([\w.]+)[^}]*\}\}")


def noop_ids() -> set[str]:
    found: set[str] = set()
    for path in APP.rglob("*.py"):
        if "tests" in path.parts or "migrations" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "gettext_noop"
                and node.args
                and isinstance(node.args[0], ast.Constant)
            ):
                found.add(node.args[0].value)
    return found


def template_ids() -> set[str]:
    found: set[str] = set()
    for pattern in TEMPLATE_GLOBS:
        for path in TEMPLATES.glob(pattern):
            text = path.read_text(encoding="utf-8")
            found.update(m.group(1) or m.group(2) for m in TRANSLATE.finditer(text))
            for opts, body in BLOCK.findall(text):
                if "{% plural %}" in body:
                    continue  # no plural blocks in these templates; keep the test simple
                if "trimmed" in opts:
                    body = " ".join(body.split())
                found.add(VARIABLE.sub(lambda m: f"%({m.group(1).split('.')[-1]})s", body))
    return found


def test_the_scans_find_something():
    assert len(noop_ids()) >= 8 and len(template_ids()) >= 80


@pytest.mark.parametrize("msgid", sorted(noop_ids()))
def test_service_message_has_an_italian_translation(msgid):
    with translation.override("it"):
        assert translation.gettext(msgid) != msgid, msgid


@pytest.mark.parametrize("msgid", sorted(template_ids()))
def test_template_message_has_an_italian_translation(msgid):
    with translation.override("it"):
        translated = translation.gettext(msgid)
    assert translated != msgid or msgid in SAME_IN_ITALIAN, msgid
    assert re.findall(r"%\(\w+\)s", translated) == re.findall(r"%\(\w+\)s", msgid)


SAME_IN_ITALIAN = {"PayPal", "Online"}
