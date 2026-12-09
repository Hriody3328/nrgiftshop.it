"""CSV for Italian Excel: `;` separator, decimal comma, UTF-8 BOM, formula-injection safe."""

import csv
from collections.abc import Iterable
from decimal import Decimal
from typing import IO, Any

_DANGEROUS = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value: str) -> str:
    """Prefix `'` when a spreadsheet would read the text as a formula."""
    return "'" + value if value.startswith(_DANGEROUS) else value


def format_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, Decimal):
        return f"{value:.2f}".replace(".", ",")
    if isinstance(value, int):
        return str(value)
    return safe_cell(str(value))


class ExcelCsvWriter:
    def __init__(self, fileobj: IO[str]) -> None:
        fileobj.write("\ufeff")  # BOM: Excel detects UTF-8
        self._writer = csv.writer(fileobj, delimiter=";", lineterminator="\r\n")

    def writerow(self, row: Iterable[Any]) -> None:
        self._writer.writerow([format_cell(v) for v in row])


def writer(fileobj: IO[str]) -> ExcelCsvWriter:
    return ExcelCsvWriter(fileobj)
