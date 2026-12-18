"""T50: Sendcloud adapter (HTTP client with mocked `requests`, signature, fake, configuration)."""

import hashlib
import hmac
import json
import logging
from unittest.mock import MagicMock, patch

import pytest
import requests
from django.db import transaction
from django.test import override_settings

from integrations.sendcloud import (
    InvalidResponse,
    NotConfigured,
    NotFound,
    ParcelRequest,
    Rejected,
    Unknown,
    get_sendcloud_client,
    is_configured,
    webhook_secret,
)
from integrations.sendcloud.client import HttpSendcloudClient
from integrations.sendcloud.fake import (
    FakeSendcloudClient,
    TransactionOpenError,
    make_parcel,
)
from integrations.sendcloud.signature import verify_signature

HTTP = "integrations.sendcloud.client.HttpSendcloudClient"
FAKE = "integrations.sendcloud.fake.FakeSendcloudClient"
SETTINGS = {
    "SENDCLOUD_CLIENT": HTTP,
    "SENDCLOUD_PUBLIC_KEY": "pub-key",
    "SENDCLOUD_SECRET_KEY": "sec-key",
    "SENDCLOUD_SHIPPING_OPTION_CODE": "brt:standard",
    "SENDCLOUD_SENDER_ADDRESS_ID": "55",
    "SENDCLOUD_FAKE_ALLOWED": False,
}
REF = "9f0b1c52-6c0e-4a43-9d62-0d3b2f0c1a11"
PII = ("Mario Rossi", "Via Segretissima", "3331234567", "mario@example.test", "TRK-SECRET-99")


@pytest.fixture(autouse=True)
def _settings():
    FakeSendcloudClient.reset()
    with override_settings(**SETTINGS):
        yield


def _resp(status=200, body=None, raw=None):
    resp = MagicMock()
    resp.status_code = status
    content = raw if raw is not None else json.dumps(body if body is not None else {}).encode()
    resp.content = content
    resp.json.side_effect = lambda: json.loads(content)
    resp.headers = {}
    resp.iter_content.side_effect = lambda chunk_size=1: iter(
        [content[i : i + 1024] for i in range(0, len(content), 1024)]
    )
    return resp


def _shipment(parcel_id=7, status="READY_TO_SEND", errors=None):
    return {
        "id": "ship-uuid-1",
        "external_reference_id": REF,
        "carrier": {"code": "brt", "name": "BRT"},
        "errors": errors or [],
        "parcels": [
            {
                "id": parcel_id,
                "tracking_number": "TRK-SECRET-99",
                "status": {"code": status, "message": "Ready to send"},
            }
        ],
    }


def _request(**kw):
    args = {
        "recipient_name": "Mario Rossi",
        "street": "Via Segretissima",
        "city": "Roma",
        "postal_code": "00100",
        "weight_g": 750,
        "external_reference": REF,
        "order_number": "NRG-1",
        "shipping_option_code": "brt:standard",
        "house_number": "12",
        "phone": "3331234567",
        "email": "mario@example.test",
        "sender_address_id": 55,
    }
    args.update(kw)
    return ParcelRequest(**args)


def _patched():
    return patch("integrations.sendcloud.client.requests.request")


# -- create_parcel ------------------------------------------------------------------------------


def test_create_parcel_request_shape_auth_and_timeouts():
    with _patched() as req:
        req.return_value = _resp(201, {"data": _shipment()})
        parcel = HttpSendcloudClient().create_parcel(_request())
    (call,) = req.call_args_list
    assert call.args == ("POST", "https://panel.sendcloud.sc/api/v3/shipments/announce")
    kw = call.kwargs
    assert kw["auth"] == ("pub-key", "sec-key")
    assert kw["timeout"] == (3, 12)
    assert kw["allow_redirects"] is False
    assert kw["json"] == {
        "from_address": {"sender_address_id": 55},
        "to_address": {
            "name": "Mario Rossi",
            "address_line_1": "Via Segretissima",
            "postal_code": "00100",
            "city": "Roma",
            "country_code": "IT",
            "house_number": "12",
            "phone_number": "3331234567",
            "email": "mario@example.test",
        },
        "ship_with": {
            "type": "shipping_option_code",
            "properties": {"shipping_option_code": "brt:standard"},
        },
        "parcels": [{"weight": {"value": "750", "unit": "g"}}],
        "order_number": "NRG-1",
        "external_reference_id": REF,
    }
    assert parcel.id == 7
    assert parcel.tracking_number == "TRK-SECRET-99"
    assert parcel.carrier_code == "brt"
    assert parcel.status_code == "READY_TO_SEND"
    assert parcel.external_reference == REF
    assert parcel.shipment_id == "ship-uuid-1"


def test_create_parcel_omits_empty_optional_fields():
    with _patched() as req:
        req.return_value = _resp(201, {"data": _shipment()})
        HttpSendcloudClient().create_parcel(_request(house_number="", phone="", email=""))
    to_address = req.call_args.kwargs["json"]["to_address"]
    assert set(to_address) == {"name", "address_line_1", "postal_code", "city", "country_code"}


def test_create_parcel_needs_sender_address():
    with _patched() as req, pytest.raises(NotConfigured):
        HttpSendcloudClient().create_parcel(_request(sender_address_id=None))
    req.assert_not_called()


def test_create_parcel_announcement_failed_is_rejected():
    with _patched() as req:
        req.return_value = _resp(200, {"data": _shipment(status="ANNOUNCEMENT_FAILED")})
        with pytest.raises(Rejected):
            HttpSendcloudClient().create_parcel(_request())
    with _patched() as req:
        errors = [{"status": "400", "code": "address_invalid", "detail": "x"}]
        req.return_value = _resp(200, {"data": _shipment(errors=errors)})
        with pytest.raises(Rejected, match="address_invalid"):
            HttpSendcloudClient().create_parcel(_request())


def test_create_parcel_duplicate_reference_returns_existing_parcel():
    with _patched() as req:
        req.side_effect = [_resp(409, {"data": {}}), _resp(200, {"data": [_shipment(9)]})]
        parcel = HttpSendcloudClient().create_parcel(_request())
    assert parcel.id == 9
    assert req.call_args_list[1].kwargs["params"]["external_reference_id"] == REF


# -- error mapping -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "exc"),
    [
        (400, Rejected),
        (401, Rejected),
        (422, Rejected),
        (404, NotFound),
        (429, Unknown),
        (500, Unknown),
        (503, Unknown),
    ],
)
def test_status_mapping(status, exc):
    body = {"errors": [{"status": str(status), "code": "invalid", "detail": "bad"}]}
    with _patched() as req:
        req.return_value = _resp(status, body)
        with pytest.raises(exc):
            HttpSendcloudClient().get_parcel(7)


def test_rejected_message_carries_sendcloud_code_only():
    body = {
        "errors": [
            {
                "code": "invalid",
                "detail": "Mario Rossi, Via Segretissima is not valid",
                "source": {"pointer": "/to_address/postal_code"},
            }
        ]
    }
    with _patched() as req:
        req.return_value = _resp(400, body)
        with pytest.raises(Rejected) as info:
            HttpSendcloudClient().create_parcel(_request())
    assert info.value.message == "Sendcloud 400 invalid /to_address/postal_code"
    assert (info.value.status, info.value.code, info.value.field) == (
        400,
        "invalid",
        "/to_address/postal_code",
    )
    assert "Rossi" not in str(info.value)


@pytest.mark.parametrize("exc", [requests.Timeout(), requests.ConnectionError()])
def test_timeout_and_connection_error_are_unknown(exc):
    with _patched() as req:
        req.side_effect = exc
        with pytest.raises(Unknown):
            HttpSendcloudClient().create_parcel(_request())


@pytest.mark.parametrize(
    "response",
    [_resp(200, raw=b"<html>"), _resp(200, [1, 2]), _resp(200, {"data": {"parcels": "x"}})],
)
def test_bad_body_is_invalid_response(response):
    with _patched() as req:
        req.return_value = response
        with pytest.raises(InvalidResponse):
            HttpSendcloudClient().create_parcel(_request())


# -- get / find / label / cancel --------------------------------------------------------------


def test_get_parcel_by_id_and_not_found():
    with _patched() as req:
        req.return_value = _resp(200, {"data": [_shipment(7)]})
        parcel = HttpSendcloudClient().get_parcel(7)
        assert parcel.id == 7
        assert req.call_args.args == ("GET", "https://panel.sendcloud.sc/api/v3/shipments")
        assert req.call_args.kwargs["params"] == {"ids": "7"}
        req.return_value = _resp(200, {"data": []})
        with pytest.raises(NotFound):
            HttpSendcloudClient().get_parcel(7)


def test_find_parcels_by_external_reference():
    with _patched() as req:
        req.return_value = _resp(200, {"data": [_shipment(7), _shipment(8)]})
        found = HttpSendcloudClient().find_parcels(REF)
        assert [p.id for p in found] == [7, 8]
        assert req.call_args.kwargs["params"] == {"external_reference_id": REF, "page_size": 100}
        req.return_value = _resp(200, {"data": []})
        assert HttpSendcloudClient().find_parcels(REF) == []


def test_label_pdf_url_accept_and_magic_check():
    with _patched() as req:
        req.return_value = _resp(200, raw=b"%PDF-1.4 body")
        assert HttpSendcloudClient().label_pdf(7) == b"%PDF-1.4 body"
        assert req.call_args.args == (
            "GET",
            "https://panel.sendcloud.sc/api/v3/parcels/7/documents/label",
        )
        assert req.call_args.kwargs["headers"] == {"Accept": "application/pdf"}
        assert req.call_args.kwargs["stream"] is True
        req.return_value = _resp(200, raw=b"<html>not a pdf</html>")
        with pytest.raises(InvalidResponse):
            HttpSendcloudClient().label_pdf(7)
        req.return_value = _resp(404, {"errors": [{"code": "not_found"}]})
        with pytest.raises(NotFound):
            HttpSendcloudClient().label_pdf(7)


def test_label_pdf_is_capped_in_size():
    big = b"%PDF-" + b"0" * (5 * 1024 * 1024)
    with _patched() as req:
        req.return_value = _resp(200, raw=big)
        with pytest.raises(InvalidResponse, match="too large"):
            HttpSendcloudClient().label_pdf(7)
        declared = _resp(200, raw=b"%PDF-1.4 x")
        declared.headers = {"Content-Length": str(10 * 1024 * 1024)}
        req.return_value = declared
        with pytest.raises(InvalidResponse, match="too large"):
            HttpSendcloudClient().label_pdf(7)
        req.return_value = _resp(200, raw=b"%PDF-" + b"0" * 1000)
        assert len(HttpSendcloudClient().label_pdf(7)) == 1005


@pytest.mark.parametrize("cancel_status", [200, 202])
def test_cancel_with_the_shipment_id_is_one_call(cancel_status):
    with _patched() as req:
        req.return_value = _resp(cancel_status, {"data": {"status": "cancelled"}})
        assert HttpSendcloudClient().cancel_parcel(7, "ship-uuid-1") is None
    assert req.call_count == 1
    assert req.call_args.args == (
        "POST",
        "https://panel.sendcloud.sc/api/v3/shipments/ship-uuid-1/cancel",
    )


def test_cancel_without_a_shipment_id_looks_it_up_first():
    with _patched() as req:
        req.side_effect = [_resp(200, {"data": [_shipment(7)]}), _resp(202, {})]
        HttpSendcloudClient().cancel_parcel(7)
    assert req.call_args_list[0].args[1].endswith("/shipments")
    assert req.call_args_list[1].args == (
        "POST",
        "https://panel.sendcloud.sc/api/v3/shipments/ship-uuid-1/cancel",
    )


def test_cancel_lookup_miss_or_bad_id_is_invalid_response_not_not_found():
    with _patched() as req:
        req.return_value = _resp(200, {"data": []})
        with pytest.raises(InvalidResponse):
            HttpSendcloudClient().cancel_parcel(7)
        req.return_value = _resp(404, {})
        with pytest.raises(InvalidResponse):
            HttpSendcloudClient().cancel_parcel(7)
    with _patched() as req:
        for bad in ("../x", "a b", "x" * 65):
            with pytest.raises(InvalidResponse):
                HttpSendcloudClient().cancel_parcel(7, bad)
        assert req.call_count == 0


def test_cancel_404_on_the_post_means_gone_and_409_is_rejected():
    with _patched() as req:
        req.return_value = _resp(404, {})
        with pytest.raises(NotFound):
            HttpSendcloudClient().cancel_parcel(7, "ship-uuid-1")
        req.return_value = _resp(409, {"errors": [{"code": "invalid", "detail": "already"}]})
        with pytest.raises(Rejected) as info:
            HttpSendcloudClient().cancel_parcel(7, "ship-uuid-1")
    assert info.value.status == 409


def test_duplicate_reference_keeps_only_our_uncancelled_parcels():
    other = _shipment(11)
    other["external_reference_id"] = "someone-else"
    cancelled = _shipment(12, status="CANCELLED")
    with _patched() as req:
        req.side_effect = [
            _resp(409, {"data": {}}),
            _resp(200, {"data": [other, cancelled, _shipment(13)]}),
        ]
        assert HttpSendcloudClient().create_parcel(_request()).id == 13
    with _patched() as req:
        req.side_effect = [_resp(409, {"data": {}}), _resp(200, {"data": [other, cancelled]})]
        with pytest.raises(Unknown):
            HttpSendcloudClient().create_parcel(_request())


# -- logging -----------------------------------------------------------------------------------


def test_logs_carry_no_pii(caplog):
    caplog.set_level(logging.DEBUG)
    with _patched() as req:
        req.return_value = _resp(201, {"data": _shipment()})
        HttpSendcloudClient().create_parcel(_request())
        req.return_value = _resp(
            400, {"errors": [{"code": "invalid", "detail": "Via Segretissima"}]}
        )
        with pytest.raises(Rejected):
            HttpSendcloudClient().create_parcel(_request())
        req.side_effect = requests.Timeout("Mario Rossi")
        with pytest.raises(Unknown):
            HttpSendcloudClient().get_parcel(7)
    assert caplog.records
    text = "\n".join(r.getMessage() for r in caplog.records)
    for secret in (*PII, "pub-key", "sec-key"):
        assert secret not in text


# -- signature ---------------------------------------------------------------------------------


def test_verify_signature():
    raw = b'{"action": "parcel_status_changed"}'
    good = hmac.new(b"s3cret", raw, hashlib.sha256).hexdigest()
    assert verify_signature(raw, good, "s3cret") is True
    assert verify_signature(raw, good.upper(), "s3cret") is True
    assert verify_signature(raw + b" ", good, "s3cret") is False
    assert verify_signature(raw, good, "other") is False
    assert verify_signature(raw, "", "s3cret") is False
    assert verify_signature(raw, good, "") is False
    assert verify_signature(raw, "not-hex", "s3cret") is False


def test_webhook_secret_defaults_to_secret_key():
    assert webhook_secret() == "sec-key"
    with override_settings(SENDCLOUD_WEBHOOK_SECRET="separate"):
        assert webhook_secret() == "separate"


# -- configuration -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({}, True),
        ({"SENDCLOUD_PUBLIC_KEY": ""}, False),
        ({"SENDCLOUD_SECRET_KEY": ""}, False),
        ({"SENDCLOUD_SHIPPING_OPTION_CODE": ""}, False),
        ({"SENDCLOUD_SENDER_ADDRESS_ID": ""}, False),  # v3 labels need a sender address
        ({"SENDCLOUD_CLIENT": FAKE, "SENDCLOUD_FAKE_ALLOWED": True}, True),
        ({"SENDCLOUD_CLIENT": FAKE, "SENDCLOUD_FAKE_ALLOWED": False}, False),
    ],
)
def test_is_configured_matrix(overrides, expected):
    with override_settings(**overrides):
        assert is_configured() is expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("55", 55), (" 7 ", 7), ("", None), ("0", None), ("-3", None), ("abc", None), ("1.5", None)],
)
def test_sender_address_id_is_a_positive_integer(raw, expected):
    from integrations.sendcloud import sender_address_id

    with override_settings(SENDCLOUD_SENDER_ADDRESS_ID=raw):
        assert sender_address_id() == expected


def test_get_client_without_keys_raises_not_configured():
    with override_settings(SENDCLOUD_PUBLIC_KEY=""), pytest.raises(NotConfigured):
        get_sendcloud_client()


def test_get_client_selects_fake_only_when_allowed():
    with override_settings(SENDCLOUD_CLIENT=FAKE, SENDCLOUD_FAKE_ALLOWED=True):
        assert isinstance(get_sendcloud_client(), FakeSendcloudClient)
    with (
        override_settings(SENDCLOUD_CLIENT=FAKE, SENDCLOUD_FAKE_ALLOWED=False),
        pytest.raises(NotConfigured),
    ):
        get_sendcloud_client()


# -- fake --------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_fake_scripting_defaults_and_call_log():
    fake = FakeSendcloudClient()
    parcel = fake.create_parcel(_request())
    assert parcel.external_reference == REF
    assert fake.label_pdf(parcel.id).startswith(b"%PDF-")
    FakeSendcloudClient.script("find_parcels", [make_parcel(id=5)], Unknown("down"))
    assert fake.find_parcels(REF)[0].id == 5
    with pytest.raises(Unknown):
        fake.find_parcels(REF)
    with pytest.raises(AssertionError, match="nothing scripted"):
        fake.get_parcel(1)
    assert [c.method for c in FakeSendcloudClient.calls] == [
        "create_parcel",
        "label_pdf",
        "find_parcels",
        "find_parcels",
        "get_parcel",
    ]


@pytest.mark.django_db(transaction=True)
def test_fake_refuses_calls_inside_a_transaction():
    fake = FakeSendcloudClient()
    fake.cancel_parcel(1)  # outside a transaction: fine
    with transaction.atomic(), pytest.raises(TransactionOpenError):
        fake.cancel_parcel(1)
