"""T23: import contracts hold; catalogue sits above notify, shop sits below notify."""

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


def test_shop_sits_between_notify_and_accounts():
    layers = [
        line.strip()
        for line in _contracts()["importlinter:contract:app-layers"]["layers"].splitlines()
    ]
    layers = [line for line in layers if line]
    assert layers.index("apps.notify") < layers.index("apps.shop") < layers.index("apps.accounts")


def test_stock_sits_between_the_ui_apps_and_catalogue():
    layers = [
        line.strip()
        for line in _contracts()["importlinter:contract:app-layers"]["layers"].splitlines()
    ]
    layers = [line for line in layers if line]
    assert (
        layers.index("apps.portal | apps.storefront")
        < layers.index("apps.stock")
        < layers.index("apps.catalogue")
    )


def test_orders_sits_between_the_ui_apps_and_stock():
    layers = [
        line.strip()
        for line in _contracts()["importlinter:contract:app-layers"]["layers"].splitlines()
    ]
    layers = [line for line in layers if line]
    assert (
        layers.index("apps.portal | apps.storefront")
        < layers.index("apps.orders")
        < layers.index("apps.stock")
    )


def test_ui_apps_cannot_import_the_paypal_ledger_writer():
    section = _contracts()["importlinter:contract:paypal-ledger-writes"]
    assert section["type"] == "forbidden"
    assert "apps.orders.services.ledger_paypal" in section["forbidden_modules"].split()
    assert {"apps.portal", "apps.storefront"} <= set(section["source_modules"].split())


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


def test_content_sits_between_catalogue_and_notify():
    layers = [
        line.strip()
        for line in _contracts()["importlinter:contract:app-layers"]["layers"].splitlines()
    ]
    layers = [line for line in layers if line]
    assert (
        layers.index("apps.catalogue") < layers.index("apps.content") < layers.index("apps.notify")
    )
