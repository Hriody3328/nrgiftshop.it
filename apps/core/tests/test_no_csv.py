"""plan-025 AC4 (owner 2026-12-25): no CSV anywhere, Excel instead. This guards against one coming
back."""

import re
from pathlib import Path

from django.conf import settings

ROOT = Path(settings.BASE_DIR)
CODE = re.compile(r"text/csv|csv_export|^\s*(?:import csv\b|from csv import)", re.MULTILINE)
# comments are not shown to anyone
COMMENTS = re.compile(r"{%\s*comment.*?{%\s*endcomment\s*%}|{#.*?#}|<!--.*?-->", re.DOTALL)
WORD = re.compile(r"\bcsv\b", re.IGNORECASE)


def _is_test(path: Path) -> bool:
    return "tests" in path.parts or path.name.startswith("test_")


def test_no_app_code_reads_or_writes_csv():
    files = [p for p in (ROOT / "apps").rglob("*.py") if not _is_test(p.relative_to(ROOT))]
    assert files
    found = [str(p.relative_to(ROOT)) for p in files if CODE.search(p.read_text("utf-8"))]
    assert not found, found


def test_no_template_mentions_csv():
    folders = [ROOT / "templates", *(ROOT / "apps").glob("**/templates")]
    files = [p for folder in folders for p in folder.rglob("*") if p.is_file()]
    assert files
    found = [
        str(p.relative_to(ROOT))
        for p in files
        if WORD.search(COMMENTS.sub("", p.read_text("utf-8")))
    ]
    assert not found, found
