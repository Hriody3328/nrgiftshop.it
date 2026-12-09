"""T23: import contracts hold and keep the catalogue between portal/storefront and notify."""

import configparser
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _contracts() -> configparser.ConfigParser:
    parser = configparser.ConfigParser()
    parser.read(ROOT / ".importlinter", encoding="utf-8")
    return parser


def test_layer_contract_places_catalogue_below_portal_and_above_notify():
    layers = [
        line.strip()
        for line in _contracts()["importlinter:contract:app-layers"]["layers"].splitlines()
    ]
    layers = [line for line in layers if line]
    assert layers.index("apps.catalogue") > layers.index("apps.portal | apps.storefront")
    assert layers.index("apps.catalogue") < layers.index("apps.notify")


def test_sdk_imports_are_forbidden_outside_integrations():
    section = _contracts()["importlinter:contract:no-sdk-outside-integrations"]
    assert "requests" in section["forbidden_modules"].split()
    assert "integrations" not in section["source_modules"].split()


def test_lint_imports_passes():
    result = subprocess.run(
        [sys.executable, "-c", "from importlinter.cli import lint_imports_command as c; c()"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 broken" in result.stdout
