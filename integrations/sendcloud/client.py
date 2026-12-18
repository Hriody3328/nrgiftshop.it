"""HTTP Sendcloud client (API v3, Shipments API) on `requests`.

One HTTP request per call (cancel and get look the shipment up first: two), no retries. Each URL is
built from validated ids; there is no generic GET-by-URL. Never log names, addresses, phones,
emails or tracking numbers: only the method, the path and the status.
"""

import logging
import re
import time
from typing import Any

import requests
from django.conf import settings

from .protocol import (
    FAILED_STATUS_CODES,
    MAX_PDF_BYTES,
    PDF_MAGIC,
    InvalidResponse,
    NotConfigured,
    NotFound,
    Parcel,
    ParcelRequest,
    Rejected,
    SendcloudError,
    Unknown,
    usable_parcels,
)

logger = logging.getLogger("integrations.sendcloud")

BASE_URL = "https://panel.sendcloud.sc/api/v3"
CONNECT_TIMEOUT = 3
READ_TIMEOUT = 12
_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_SAFE = re.compile(r"[^A-Za-z0-9_./-]")


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _safe(value: Any, limit: int = 60) -> str:
    return _SAFE.sub("", _text(value))[:limit]


def _rejected(body: Any, status: int) -> Rejected:
    """A Rejected carrying the HTTP status, Sendcloud's error code and the field pointer. The
    `detail` text is dropped: it may echo the address we sent."""
    errors = body.get("errors") if isinstance(body, dict) else None
    first = errors[0] if isinstance(errors, list) and errors and isinstance(errors[0], dict) else {}
    source = first.get("source")
    code = _safe(first.get("code"))
    field = _safe(source.get("pointer") if isinstance(source, dict) else "")
    message = f"Sendcloud {status} {code} {field}".strip()
    return Rejected(message, status=status, code=code, field=field)


def parse_shipment(shipment: Any) -> list[Parcel]:
    """Parcels of one v3 shipment object."""
    if not isinstance(shipment, dict) or not isinstance(shipment.get("parcels"), list):
        raise InvalidResponse("shipment without parcels")
    carrier = shipment.get("carrier")
    carrier_code = _text(carrier.get("code")) if isinstance(carrier, dict) else ""
    parcels: list[Parcel] = []
    for raw in shipment["parcels"]:
        if not isinstance(raw, dict) or not isinstance(raw.get("id"), int):
            raise InvalidResponse("parcel without an integer id")
        status = raw.get("status")
        status = status if isinstance(status, dict) else {}
        parcels.append(
            Parcel(
                id=raw["id"],
                tracking_number=_text(raw.get("tracking_number")),
                carrier_code=carrier_code,
                status_code=_text(status.get("code")),
                status_message=_text(status.get("message")),
                external_reference=_text(shipment.get("external_reference_id")),
                shipment_id=_text(shipment.get("id")),
            )
        )
    return parcels


class HttpSendcloudClient:
    def __init__(self) -> None:
        self.public_key = getattr(settings, "SENDCLOUD_PUBLIC_KEY", "")
        self.secret_key = getattr(settings, "SENDCLOUD_SECRET_KEY", "")
        if not self.public_key or not self.secret_key:
            raise NotConfigured("Sendcloud keys are not set")

    @classmethod
    def is_configured(cls) -> bool:
        if not getattr(settings, "SENDCLOUD_SHIPPING_OPTION_CODE", ""):
            return False
        try:
            cls()
        except NotConfigured:
            return False
        return True

    # -- transport ---------------------------------------------------------------------------

    def _send(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        accept: str = "application/json",
        stream: bool = False,
    ) -> requests.Response:
        started = time.monotonic()
        try:
            resp = requests.request(
                method,
                BASE_URL + path,
                params=params,
                json=json_body,
                headers={"Accept": accept},
                auth=(self.public_key, self.secret_key),
                timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
                allow_redirects=False,
                stream=stream,
            )
        except (requests.Timeout, requests.ConnectionError) as exc:
            logger.warning("sendcloud %s %s failed: %s", method, path, type(exc).__name__)
            raise Unknown(f"{type(exc).__name__} calling Sendcloud") from exc
        except requests.RequestException as exc:
            logger.warning("sendcloud %s %s failed: %s", method, path, type(exc).__name__)
            raise Unknown(f"{type(exc).__name__} calling Sendcloud") from exc
        logger.info(
            "sendcloud %s %s -> %s %.2fs",
            method,
            path,
            resp.status_code,
            time.monotonic() - started,
        )
        return resp

    @staticmethod
    def _body(resp: requests.Response) -> Any:
        try:
            return resp.json() if resp.content else {}
        except ValueError:
            return None

    def _raise_for_status(self, resp: requests.Response) -> None:
        status = resp.status_code
        if 200 <= status < 300:
            return
        if status == 404:
            raise NotFound("Sendcloud 404")
        if status >= 500 or status in (408, 429):
            raise Unknown(f"Sendcloud {status}")
        raise _rejected(self._body(resp), status)

    def _json(self, resp: requests.Response) -> dict[str, Any]:
        self._raise_for_status(resp)
        body = self._body(resp)
        if not isinstance(body, dict):
            raise InvalidResponse("Sendcloud answered with a body that is not a JSON object")
        return body

    @staticmethod
    def _id(value: str) -> str:
        if not _ID.match(value):
            raise InvalidResponse("invalid shipment id")
        return value

    # -- Protocol ----------------------------------------------------------------------------

    def create_parcel(self, request: ParcelRequest) -> Parcel:
        if request.sender_address_id is None:
            # v3 requires a from_address; the shop's saved sender address id is the simplest form.
            raise NotConfigured("SENDCLOUD_SENDER_ADDRESS_ID is not set")
        to_address: dict[str, Any] = {
            "name": request.recipient_name,
            "address_line_1": request.street,
            "postal_code": request.postal_code,
            "city": request.city,
            "country_code": request.country,
        }
        for key, value in (
            ("house_number", request.house_number),
            ("phone_number", request.phone),
            ("email", request.email),
        ):
            if value:
                to_address[key] = value
        payload: dict[str, Any] = {
            "from_address": {"sender_address_id": request.sender_address_id},
            "to_address": to_address,
            "ship_with": {
                "type": "shipping_option_code",
                "properties": {"shipping_option_code": request.shipping_option_code},
            },
            "parcels": [{"weight": {"value": str(request.weight_g), "unit": "g"}}],
            "order_number": request.order_number,
            "external_reference_id": request.external_reference,
        }
        resp = self._send("POST", "/shipments/announce", json_body=payload)
        if resp.status_code == 409:
            # Same external_reference_id was already announced: the first call did work.
            found = usable_parcels(
                self.find_parcels(request.external_reference), request.external_reference
            )
            if not found:
                raise Unknown("Sendcloud reports a duplicate reference but none was found")
            return found[0]
        body = self._json(resp)
        data = body.get("data")
        parcels = parse_shipment(data)
        errors = data.get("errors") if isinstance(data, dict) else None
        if not parcels:
            raise InvalidResponse("shipment without parcels")
        if errors or parcels[0].status_code in FAILED_STATUS_CODES:
            # A 2xx does not guarantee the carrier accepted it; a failed announcement is not billed.
            first = errors[0] if isinstance(errors, list) and errors else {}
            code = _safe(first.get("code")) if isinstance(first, dict) else ""
            raise Rejected(f"Sendcloud announcement failed {code}".strip(), code=code)
        return parcels[0]

    def _shipments_for_parcel(self, parcel_id: int) -> list[Any]:
        body = self._json(self._send("GET", "/shipments", params={"ids": str(int(parcel_id))}))
        data = body.get("data")
        if not isinstance(data, list):
            raise InvalidResponse("shipments answer without a data list")
        return data

    def _find_in(self, parcel_id: int) -> Parcel:
        for shipment in self._shipments_for_parcel(parcel_id):
            for parcel in parse_shipment(shipment):
                if parcel.id == parcel_id:
                    return parcel
        raise NotFound("parcel not found")

    def get_parcel(self, parcel_id: int) -> Parcel:
        return self._find_in(parcel_id)

    def find_parcels(self, external_reference: str) -> list[Parcel]:
        body = self._json(
            self._send(
                "GET",
                "/shipments",
                params={"external_reference_id": external_reference, "page_size": 100},
            )
        )
        data = body.get("data")
        if not isinstance(data, list):
            raise InvalidResponse("shipments answer without a data list")
        parcels = [p for shipment in data for p in parse_shipment(shipment)]
        return parcels

    def label_pdf(self, parcel_id: int) -> bytes:
        resp = self._send(
            "GET",
            f"/parcels/{int(parcel_id)}/documents/label",
            accept="application/pdf",
            stream=True,
        )
        try:
            self._raise_for_status(resp)
            declared = resp.headers.get("Content-Length", "") if resp.headers else ""
            if str(declared).isdigit() and int(declared) > MAX_PDF_BYTES:
                raise InvalidResponse("label PDF is too large")
            chunks: list[bytes] = []
            size = 0
            for chunk in resp.iter_content(chunk_size=64 * 1024):
                size += len(chunk)
                if size > MAX_PDF_BYTES:
                    raise InvalidResponse("label PDF is too large")
                chunks.append(chunk)
        finally:
            resp.close()
        content = b"".join(chunks)
        if not content.startswith(PDF_MAGIC):
            raise InvalidResponse("label answer is not a PDF")
        return content

    def cancel_parcel(self, parcel_id: int, shipment_id: str = "") -> None:
        """One POST when the shipment id is known, else a lookup first. A miss in the lookup or a
        bad id is `InvalidResponse`; only a 404 of the cancel POST itself (`NotFound`) means the
        shipment is already gone."""
        if not shipment_id:
            try:
                shipment_id = self._find_in(parcel_id).shipment_id
            except NotFound:
                raise InvalidResponse("parcel not found when looking up its shipment") from None
            if not shipment_id:
                raise InvalidResponse("parcel without a shipment id")
        resp = self._send("POST", f"/shipments/{self._id(shipment_id)}/cancel")
        self._raise_for_status(resp)  # 200 cancelled and 202 queued both count as accepted


__all__ = ["HttpSendcloudClient", "SendcloudError", "parse_shipment"]
