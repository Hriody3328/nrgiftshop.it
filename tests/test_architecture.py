"""T23: import contracts hold; catalogue sits above notify, shop sits below notify."""

import ast
import configparser
import os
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


def test_marketing_sits_between_fulfilment_and_orders():
    layers = [
        line.strip()
        for line in _contracts()["importlinter:contract:app-layers"]["layers"].splitlines()
    ]
    layers = [line for line in layers if line]
    assert (
        layers.index("apps.fulfilment")
        < layers.index("apps.marketing")
        < layers.index("apps.orders")
    )
    assert layers.index("apps.payments") < layers.index("apps.marketing")


def test_marketing_is_listed_in_the_money_and_carrier_contracts():
    ledger = _contracts()["importlinter:contract:paypal-ledger-writes"]["source_modules"].split()
    sendcloud = _contracts()["importlinter:contract:sendcloud-adapter-only-in-fulfilment"][
        "source_modules"
    ].split()
    assert "apps.marketing" in ledger and "apps.marketing" in sendcloud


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


def test_payments_sits_between_the_ui_apps_and_orders():
    layers = [
        line.strip()
        for line in _contracts()["importlinter:contract:app-layers"]["layers"].splitlines()
    ]
    layers = [line for line in layers if line]
    assert (
        layers.index("apps.portal | apps.storefront")
        < layers.index("apps.payments")
        < layers.index("apps.orders")
    )


def test_fulfilment_sits_between_payments_and_orders():
    layers = [
        line.strip()
        for line in _contracts()["importlinter:contract:app-layers"]["layers"].splitlines()
    ]
    layers = [line for line in layers if line]
    assert layers.index("apps.payments") < layers.index("apps.fulfilment")
    assert layers.index("apps.fulfilment") < layers.index("apps.orders")


def test_fulfilment_cannot_import_the_paypal_ledger_writer():
    sources = set(
        _contracts()["importlinter:contract:paypal-ledger-writes"]["source_modules"].split()
    )
    assert "apps.fulfilment" in sources


def test_only_payments_can_import_the_paypal_ledger_writer():
    section = _contracts()["importlinter:contract:paypal-ledger-writes"]
    assert section["type"] == "forbidden"
    assert "apps.orders.services.ledger_paypal" in section["forbidden_modules"].split()
    sources = set(section["source_modules"].split())
    assert "apps.payments" not in sources
    assert {"apps.portal", "apps.storefront", "apps.orders", "apps.core", "apps.stock"} <= sources


def test_ui_apps_cannot_import_the_paypal_adapter():
    section = _contracts()["importlinter:contract:paypal-adapter-only-in-payments"]
    assert section["type"] == "forbidden"
    assert "integrations.paypal" in section["forbidden_modules"].split()
    assert {"apps.portal", "apps.storefront"} <= set(section["source_modules"].split())


def test_only_fulfilment_can_import_the_sendcloud_adapter():
    section = _contracts()["importlinter:contract:sendcloud-adapter-only-in-fulfilment"]
    assert section["type"] == "forbidden"
    assert "integrations.sendcloud" in section["forbidden_modules"].split()
    sources = set(section["source_modules"].split())
    assert "apps.fulfilment" not in sources
    assert {"apps.portal", "apps.orders", "apps.payments", "apps.core", "config"} <= sources
    # every other app package is listed, so a new one cannot slip past
    others = {f"apps.{p.name}" for p in (ROOT / "apps").iterdir() if (p / "__init__.py").exists()}
    assert others - {"apps.fulfilment"} <= sources


def _imported_modules(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            names.add(base)
            names.update(f"{base}.{alias.name}" for alias in node.names)
            if node.level:  # relative import inside apps.payments.*
                names.add(f"<relative>{'.' * node.level}{base}")
                names.update(f"<relative>{'.' * node.level}{base}.{a.name}" for a in node.names)
    return names


def test_only_the_gate_imports_ledger_paypal_inside_payments():
    gate = ROOT / "apps/payments/services/gate.py"
    offenders = []
    for path in (ROOT / "apps/payments").rglob("*.py"):
        if path == gate or "tests" in path.relative_to(ROOT).parts:
            continue
        if any(name.endswith("ledger_paypal") for name in _imported_modules(path)):
            offenders.append(str(path.relative_to(ROOT)))
    assert not offenders, f"only payments/services/gate.py may import ledger_paypal: {offenders}"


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
        # One encoding on both ends: with PYTHONIOENCODING=utf-8 the child writes UTF-8, and on
        # Windows the parent would read it as cp1252 and lose the whole output (stdout None).
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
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
