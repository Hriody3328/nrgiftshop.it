"""Scriptable fake Sendcloud client for tests (never allowed outside the test settings).

State is class-level; call `FakeSendcloudClient.reset()` before each test.

    FakeSendcloudClient.script("create_parcel", make_parcel(id=7))   # typed result
    FakeSendcloudClient.script("create_parcel", Unknown("timeout"))  # exception instance: raised
    FakeSendcloudClient.script("label_pdf", lambda **kw: b"%PDF-1.4 ...")
    FakeSendcloudClient.script_always("find_parcels", [])

`create_parcel` and `label_pdf` have defaults when nothing is scripted. Every call asserts that no
DB transaction is open (plan-006 S15: never call out while holding a lock) and is logged in `calls`.
"""

import itertools
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, ClassVar

from django.db import connections

from .protocol import Parcel, ParcelRequest


class TransactionOpenError(AssertionError):
    """A Sendcloud call was made while a DB transaction was open."""


@dataclass(frozen=True)
class Call:
    method: str
    kwargs: dict[str, Any]


def assert_no_open_transaction() -> None:
    """Same rule as the PayPal fake: test-case wrappers pass, any other atomic block fails."""
    for conn in connections.all(initialized_only=True):
        for block in conn.atomic_blocks:
            if not getattr(block, "_from_testcase", False):
                raise TransactionOpenError(
                    f"Sendcloud call inside an open DB transaction (connection {conn.alias})"
                )


_COUNTER = itertools.count(1)
DEFAULT_PDF = b"%PDF-1.4\n%fake label\n"


def make_parcel(**overrides: Any) -> Parcel:
    values: dict[str, Any] = {
        "id": 1000 + next(_COUNTER),
        "tracking_number": "FAKETRACK123",
        "carrier_code": "brt",
        "status_code": "READY_TO_SEND",
        "status_message": "Ready to send",
        "external_reference": "",
    }
    values.update(overrides)
    return Parcel(**values)


class FakeSendcloudClient:
    calls: ClassVar[list[Call]] = []
    _queues: ClassVar[dict[str, deque[Any]]] = defaultdict(deque)
    _always: ClassVar[dict[str, Any]] = {}

    @classmethod
    def is_configured(cls) -> bool:
        return True

    # -- test API ----------------------------------------------------------------------------

    @classmethod
    def reset(cls) -> None:
        cls.calls = []
        cls._queues = defaultdict(deque)
        cls._always = {}

    @classmethod
    def script(cls, method: str, *items: Any) -> None:
        cls._queues[method].extend(items)

    @classmethod
    def script_always(cls, method: str, item: Any) -> None:
        cls._always[method] = item

    @classmethod
    def calls_to(cls, method: str) -> list[Call]:
        return [c for c in cls.calls if c.method == method]

    # -- engine ------------------------------------------------------------------------------

    def _next(self, method: str, kwargs: dict[str, Any], default: Callable[[], Any] | None) -> Any:
        assert_no_open_transaction()
        cls = type(self)
        cls.calls.append(Call(method, dict(kwargs)))
        queue = cls._queues[method]
        if queue:
            item = queue.popleft()
        elif method in cls._always:
            item = cls._always[method]
        elif default is not None:
            item = default()
        else:
            raise AssertionError(f"FakeSendcloudClient.{method} called with nothing scripted")
        if callable(item) and not isinstance(item, type):
            item = item(**kwargs)
        if isinstance(item, BaseException):
            raise item
        return item

    # -- Protocol ----------------------------------------------------------------------------

    def create_parcel(self, request: ParcelRequest) -> Parcel:
        result: Parcel = self._next(
            "create_parcel",
            {"request": request},
            lambda: make_parcel(external_reference=request.external_reference),
        )
        return result

    def get_parcel(self, parcel_id: int) -> Parcel:
        result: Parcel = self._next("get_parcel", {"parcel_id": parcel_id}, None)
        return result

    def find_parcels(self, external_reference: str) -> list[Parcel]:
        result: list[Parcel] = self._next(
            "find_parcels", {"external_reference": external_reference}, None
        )
        return result

    def label_pdf(self, parcel_id: int) -> bytes:
        result: bytes = self._next("label_pdf", {"parcel_id": parcel_id}, lambda: DEFAULT_PDF)
        return result

    def cancel_parcel(self, parcel_id: int, shipment_id: str = "") -> None:
        self._next(
            "cancel_parcel", {"parcel_id": parcel_id, "shipment_id": shipment_id}, lambda: None
        )
