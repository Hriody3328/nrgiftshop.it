import json
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
import requests
from django.core.cache import caches
from django.db import transaction
from django.test import override_settings

from integrations.paypal import (
    AlreadyCaptured,
    Declined,
    InvalidAmount,
    NotApproved,
    NotConfigured,
    NotFound,
    PayPalError,
    ServerError,
    Timeout,
    get_paypal_client,
    is_configured,
)
from integrations.paypal import client as paypal_client
from integrations.paypal.client import HttpPayPalClient, clear_token_cache
from integrations.paypal.fake import (
    FakePayPalClient,
    TransactionOpenError,
    capture_json,
    completed_capture,
    completed_order,
    declined_capture,
    order_json,
    pending_capture,
    refund_json,
    webhook_event_json,
    webhook_json,
)
from integrations.paypal.protocol import format_amount, parse_amount, parse_up_capture_id
from integrations.paypal.redact import REDACTED, redact

SETTINGS = {
    "PAYPAL_MODE": "sandbox",
    "PAYPAL_CLIENT_ID": "cid",
    "PAYPAL_CLIENT_SECRET": "secret",
    "PAYPAL_MERCHANT_ID": "MERCHANT123",
    "PAYPAL_WEBHOOK_ID": "WH1",
    "PAYPAL_CLIENT": "integrations.paypal.client.HttpPayPalClient",
}


@pytest.fixture(autouse=True)
def _paypal_settings():
    clear_token_cache()
    FakePayPalClient.reset()
    with override_settings(**SETTINGS):
        yield
    clear_token_cache()


def _resp(status=200, body=None, headers=None, raw=None):
    resp = MagicMock()
    resp.status_code = status
    resp.headers = headers or {}
    content = raw if raw is not None else json.dumps(body if body is not None else {}).encode()
    resp.content = content
    resp.json.side_effect = lambda: json.loads(content)
    return resp


TOKEN = {"access_token": "tok-1", "expires_in": 32000, "token_type": "Bearer"}


def _router(api_response, token=TOKEN):
    """requests.request side effect: OAuth gets a token, any other URL gets `api_response`."""

    def side_effect(method, url, **kwargs):
        if url.endswith("/v1/oauth2/token"):
            return _resp(200, token)
        if isinstance(api_response, Exception):
            raise api_response
        return api_response

    return side_effect


def _api_calls(mock):
    return [c for c in mock.call_args_list if not c.args[1].endswith("/v1/oauth2/token")]


def _create(client, **kw):
    args = {
        "amount": Decimal("10.50"),
        "currency": "EUR",
        "custom_id": "attempt-1",
        "invoice_id": "NRG-1",
        "request_id": "req-1",
        "locale": "it",
    }
    args.update(kw)
    return client.create_order(**args)


# -- construction, base URL, configuration ----------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "base"),
    [("sandbox", "https://api-m.sandbox.paypal.com"), ("live", "https://api-m.paypal.com")],
)
def test_base_url_from_mode(mode, base):
    with override_settings(PAYPAL_MODE=mode):
        client = HttpPayPalClient()
        with patch("integrations.paypal.client.requests.request") as req:
            req.side_effect = _router(_resp(200, order_json()))
            client.get_order("ORD0001")
    urls = [c.args[1] for c in req.call_args_list]
    assert urls == [f"{base}/v1/oauth2/token", f"{base}/v2/checkout/orders/ORD0001"]


def test_not_configured_without_keys_or_with_bad_mode():
    with override_settings(PAYPAL_CLIENT_ID="", PAYPAL_CLIENT_SECRET=""):
        with pytest.raises(NotConfigured):
            get_paypal_client()
        assert is_configured() is False
    with override_settings(PAYPAL_MODE="prod"), pytest.raises(NotConfigured):
        HttpPayPalClient()
    assert is_configured() is True


def test_get_paypal_client_uses_setting_and_fake_is_always_configured():
    with override_settings(PAYPAL_CLIENT="integrations.paypal.fake.FakePayPalClient"):
        assert isinstance(get_paypal_client(), FakePayPalClient)
        assert is_configured() is True


# -- token ------------------------------------------------------------------------------------


def test_token_cached_in_memory_only_and_reused():
    backend = caches["default"]
    client = HttpPayPalClient()
    with (
        patch("integrations.paypal.client.requests.request") as req,
        patch.object(type(backend), "set") as cache_set,
        patch.object(type(backend), "add") as cache_add,
        patch.object(type(backend), "get") as cache_get,
    ):
        req.side_effect = _router(_resp(200, order_json()))
        client.get_order("ORD0001")
        client.get_order("ORD0002")
    token_calls = [c for c in req.call_args_list if c.args[1].endswith("/v1/oauth2/token")]
    assert len(token_calls) == 1  # second call reused the in-memory token
    assert token_calls[0].kwargs["auth"] == ("cid", "secret")
    assert ("sandbox", "cid") in paypal_client._TOKENS
    assert _api_calls(req)[1].kwargs["headers"]["Authorization"] == "Bearer tok-1"
    # T54: the Django cache (DB-backed here) is never touched
    cache_set.assert_not_called()
    cache_add.assert_not_called()
    cache_get.assert_not_called()


def test_token_refreshed_before_expiry_and_keyed_by_mode_and_client():
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        # expires_in 30 s is inside the 60 s safety margin: refetched every call
        req.side_effect = _router(_resp(200, order_json()), token={**TOKEN, "expires_in": 30})
        client.get_order("A")
        client.get_order("B")
    assert len([c for c in req.call_args_list if c.args[1].endswith("/oauth2/token")]) == 2
    with override_settings(PAYPAL_CLIENT_ID="other"):
        HttpPayPalClient()  # different key must not share a token
    assert ("sandbox", "other") not in paypal_client._TOKENS


def test_token_dropped_after_401():
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        req.side_effect = _router(_resp(401, {"name": "AUTHENTICATION_FAILURE"}))
        with pytest.raises(PayPalError) as err:
            client.get_order("ORD0001")
    assert err.value.status_code == 401
    assert ("sandbox", "cid") not in paypal_client._TOKENS


# -- request shape ----------------------------------------------------------------------------


def test_create_order_request_shape():
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        req.side_effect = _router(_resp(201, order_json(amount="10.50")))
        order = _create(client, description="NR Gift Shop")
    call = _api_calls(req)[0]
    assert call.args[:2] == ("POST", "https://api-m.sandbox.paypal.com/v2/checkout/orders")
    headers = call.kwargs["headers"]
    assert headers["PayPal-Request-Id"] == "req-1"
    assert headers["Prefer"] == "return=representation"
    assert headers["Content-Type"] == "application/json"
    body = json.loads(call.kwargs["data"])
    assert body["intent"] == "CAPTURE"
    (unit,) = body["purchase_units"]
    assert unit["amount"] == {"currency_code": "EUR", "value": "10.50"}
    assert unit["custom_id"] == "attempt-1"
    assert unit["invoice_id"] == "NRG-1"
    ctx = body["payment_source"]["paypal"]["experience_context"]
    assert ctx == {
        "shipping_preference": "NO_SHIPPING",
        "user_action": "PAY_NOW",
        "locale": "it-IT",
    }
    assert order.amount == Decimal("10.50")
    assert call.kwargs["allow_redirects"] is False


def test_capture_and_refund_send_request_id():
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        req.side_effect = _router(_resp(201, completed_order()))
        client.capture_order("ORD0001", request_id="cap-req")
        req.side_effect = _router(_resp(201, refund_json()))
        client.refund_capture(
            "CAP0001",
            amount=Decimal("5"),
            currency="EUR",
            custom_id="rr-1",
            note_to_payer="Refund",
            request_id="ref-req",
        )
    capture, refund = _api_calls(req)
    assert capture.args[1].endswith("/v2/checkout/orders/ORD0001/capture")
    assert capture.kwargs["headers"]["PayPal-Request-Id"] == "cap-req"
    assert refund.args[1].endswith("/v2/payments/captures/CAP0001/refund")
    assert refund.kwargs["headers"]["PayPal-Request-Id"] == "ref-req"
    assert json.loads(refund.kwargs["data"]) == {
        "amount": {"currency_code": "EUR", "value": "5.00"},
        "custom_id": "rr-1",
        "note_to_payer": "Refund",
    }


def test_get_calls_carry_no_request_id():
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        req.side_effect = _router(_resp(200, completed_capture()))
        client.get_capture("CAP0001")
    assert "PayPal-Request-Id" not in _api_calls(req)[0].kwargs["headers"]


def test_ids_are_validated_before_any_request():
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        for bad in ["../x", "a/b", "", "a?b", "x" * 80]:
            with pytest.raises(NotFound):
                client.get_capture(bad)
            with pytest.raises(NotFound):
                client.get_order(bad)
    req.assert_not_called()


# -- timeouts and retries (T51) ---------------------------------------------------------------


def test_timeouts_within_15_seconds_and_no_retry():
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        req.side_effect = _router(requests.Timeout("slow"))
        with pytest.raises(Timeout):
            client.get_capture("CAP0001")
    api = _api_calls(req)
    assert len(api) == 1  # no retry
    connect, read = api[0].kwargs["timeout"]
    assert (connect, read) == (3, 12)
    assert connect + read <= 15
    token_connect, token_read = req.call_args_list[0].kwargs["timeout"]
    assert token_connect + token_read <= 15


def test_a_per_call_timeout_lowers_the_budget_of_that_call():
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        req.side_effect = _router(requests.Timeout("slow"))
        for call in (
            lambda: client.get_capture("CAP0001", timeout=5),
            lambda: client.get_order("ORD0001", timeout=5),
        ):
            with pytest.raises(Timeout):
                call()
    for api in _api_calls(req):
        connect, read = api.kwargs["timeout"]
        assert connect + read <= 5


def test_ids_longer_than_the_db_columns_are_refused_before_any_call():
    from integrations.paypal.protocol import valid_id

    assert valid_id("A" * 40) and not valid_id("A" * 41)
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        for call in (client.get_capture, client.get_order, client.get_refund):
            with pytest.raises(NotFound):
                call("A" * 41)
    req.assert_not_called()


def test_connection_error_is_an_unknown_outcome_timeout():
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        req.side_effect = _router(requests.ConnectionError("boom"))
        with pytest.raises(Timeout):
            client.capture_order("ORD0001", request_id="r")
    assert len(_api_calls(req)) == 1


def test_verify_timeout_at_most_10_seconds():
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        req.side_effect = _router(_resp(200, {"verification_status": "SUCCESS"}))
        client.verify_webhook_signature(raw_body=b"{}", headers=_wh_headers(), webhook_id="WH1")
    connect, read = _api_calls(req)[0].kwargs["timeout"]
    assert connect + read <= 10


# -- error mapping ----------------------------------------------------------------------------


def _error(status, issue=None, name="UNPROCESSABLE_ENTITY", debug_id="dbg-123"):
    body = {"name": name, "message": "m", "debug_id": debug_id}
    if issue:
        body["details"] = [{"issue": issue, "description": "d"}]
    return _resp(status, body)


@pytest.mark.parametrize(
    ("status", "issue", "exc"),
    [
        (422, "INSTRUMENT_DECLINED", Declined),
        (422, "TRANSACTION_REFUSED", Declined),
        (422, "ORDER_NOT_APPROVED", NotApproved),
        (422, "ORDER_ALREADY_CAPTURED", AlreadyCaptured),
        (404, "RESOURCE_NOT_FOUND", NotFound),
        (400, "INVALID_RESOURCE_ID", NotFound),
        (500, None, ServerError),
        (503, None, ServerError),
        (422, "SOMETHING_ELSE", PayPalError),
        (400, "MALFORMED_REQUEST_JSON", PayPalError),
    ],
)
def test_error_mapping_keeps_debug_id(status, issue, exc):
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        req.side_effect = _router(_error(status, issue))
        with pytest.raises(exc) as err:
            client.capture_order("ORD0001", request_id="r")
    assert type(err.value) is exc
    assert err.value.debug_id == "dbg-123"
    assert err.value.status_code == status
    assert err.value.issue == issue


def test_error_debug_id_falls_back_to_header_and_html_body_is_ok():
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        req.side_effect = _router(
            _resp(502, raw=b"<html>bad gateway</html>", headers={"Paypal-Debug-Id": "hdr-1"})
        )
        with pytest.raises(ServerError) as err:
            client.get_order("ORD0001")
    assert err.value.debug_id == "hdr-1"


def test_non_object_success_body_is_refused():
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        req.side_effect = _router(_resp(200, raw=b"[1,2]"))
        with pytest.raises(PayPalError):
            client.get_order("ORD0001")


# -- amounts ----------------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["10", "10.5", "10.50", "0.01", "1234.56"])
def test_parse_amount_accepts_plain_numbers(value):
    assert parse_amount(value) == Decimal(value)


@pytest.mark.parametrize(
    "value",
    ["10.505", "1.234", "-1.00", "1e3", " 1.00", "1,50", "abc", "", ".5", None, 10.5, "NaN"],
)
def test_parse_amount_refuses_everything_else(value):
    with pytest.raises(InvalidAmount):
        parse_amount(value)


def test_format_amount_refuses_three_decimals_floats_and_non_positive():
    assert format_amount(Decimal("10")) == "10.00"
    for bad in (Decimal("10.001"), 10.5, Decimal("0"), Decimal("-1"), Decimal("NaN")):
        with pytest.raises(InvalidAmount):
            format_amount(bad)  # type: ignore[arg-type]


def test_response_with_three_decimals_is_refused():
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        req.side_effect = _router(_resp(200, capture_json(amount="10.005")))
        with pytest.raises(InvalidAmount):
            client.get_capture("CAP0001")


def test_create_order_with_three_decimals_makes_no_request():
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req, pytest.raises(InvalidAmount):
        _create(client, amount=Decimal("1.005"))
    req.assert_not_called()


# -- parsing ----------------------------------------------------------------------------------


def test_capture_parsed_fields_and_redacted_raw():
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        req.side_effect = _router(_resp(200, completed_capture(id="CAPX", order_id="ORDX")))
        cap = client.get_capture("CAPX")
    assert (cap.id, cap.status, cap.amount, cap.currency) == (
        "CAPX",
        "COMPLETED",
        Decimal("10.00"),
        "EUR",
    )
    assert cap.payee_merchant_id == "MERCHANT123"
    assert (cap.custom_id, cap.invoice_id, cap.paypal_order_id) == ("attempt-1", "NRG-1", "ORDX")
    assert (cap.fee, cap.net, cap.create_time) == (
        Decimal("0.60"),
        Decimal("9.40"),
        "2026-12-15T10:00:00Z",
    )
    assert cap.raw["payee"]["email_address"] == REDACTED


def test_pending_and_declined_builders_parse():
    from integrations.paypal.protocol import parse_capture

    assert parse_capture(pending_capture()).status == "PENDING"
    assert parse_capture(pending_capture()).fee is None
    assert parse_capture(declined_capture()).status == "DECLINED"


def test_order_parse_embeds_captures_and_redacts_payer():
    from integrations.paypal.protocol import parse_order

    order = parse_order(completed_order())
    assert order.status == "COMPLETED"
    assert order.payee_merchant_id == "MERCHANT123"
    (cap,) = order.captures
    assert cap.paypal_order_id == "ORD0001"  # fallback: the order we are inside
    dumped = json.dumps(order.raw)
    assert "mario" not in dumped.lower()
    assert "Rossi" not in dumped
    assert "Via Roma" not in dumped


def test_links_up_regex_is_strict():
    ok = [
        {
            "rel": "up",
            "href": "https://api.sandbox.paypal.com/v2/payments/captures/3Y662965014333303",
        }
    ]
    assert parse_up_capture_id(ok) == "3Y662965014333303"
    assert (
        parse_up_capture_id(
            [{"rel": "up", "href": "https://api-m.paypal.com/v2/payments/captures/ABC-1"}]
        )
        == "ABC-1"
    )
    for href in [
        "https://evil.example.com/v2/payments/captures/ABC",
        "https://api.paypal.com.evil.com/v2/payments/captures/ABC",
        "http://api.paypal.com/v2/payments/captures/ABC",
        "https://api.paypal.com/v2/payments/captures/ABC/refund",
        "https://api.paypal.com/v2/payments/captures/ABC?x=1",
        "https://api.paypal.com/v2/checkout/orders/ABC",
    ]:
        assert parse_up_capture_id([{"rel": "up", "href": href}]) is None
    assert parse_up_capture_id([{"rel": "self", "href": ok[0]["href"]}]) is None
    assert parse_up_capture_id(None) is None


def test_refund_parse_has_custom_id_and_parent_capture():
    from integrations.paypal.protocol import parse_refund

    refund = parse_refund(refund_json(id="R1", capture_id="CAPZ", custom_id="rr-9"))
    assert (refund.id, refund.capture_id, refund.custom_id) == ("R1", "CAPZ", "rr-9")
    assert refund.amount == Decimal("5.00")


def test_get_webhook_parses():
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        req.side_effect = _router(_resp(200, webhook_json()))
        hook = client.get_webhook("WEBHOOK123")
    assert hook.id == "WEBHOOK123"
    assert "PAYMENT.CAPTURE.COMPLETED" in hook.event_types
    assert _api_calls(req)[0].args[1].endswith("/v1/notifications/webhooks/WEBHOOK123")


# -- webhook signature (T18) ------------------------------------------------------------------


def _wh_headers():
    return {
        "PAYPAL-AUTH-ALGO": "SHA256withRSA",
        "paypal-cert-url": "https://api.sandbox.paypal.com/v1/notifications/certs/CERT-1",
        "PayPal-Transmission-Id": "tid-1",
        "PAYPAL-TRANSMISSION-SIG": "sig==",
        "PAYPAL-TRANSMISSION-TIME": "2026-12-15T10:00:00Z",
    }


# Odd formatting on purpose (spacing, escapes, 1.10): a re-serialised body would differ.
RAW_EVENT = b'{"id" :"WH-1",  "z":1, "a":"caf\\u00e9",\n "amount":{"value":"10.00" ,"n":1.10}}'


def test_verify_splices_raw_bytes_unchanged():
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        req.side_effect = _router(_resp(200, {"verification_status": "SUCCESS"}))
        assert (
            client.verify_webhook_signature(
                raw_body=RAW_EVENT, headers=_wh_headers(), webhook_id="WH1"
            )
            is True
        )
    call = _api_calls(req)[0]
    sent = call.kwargs["data"]
    assert isinstance(sent, bytes)
    assert RAW_EVENT in sent  # byte-identical, T18
    assert sent.endswith(RAW_EVENT + b"}")
    parsed = json.loads(sent)
    assert parsed["webhook_id"] == "WH1"
    assert parsed["transmission_id"] == "tid-1"
    assert parsed["transmission_sig"] == "sig=="
    assert parsed["cert_url"].startswith("https://api.sandbox.paypal.com/")
    assert parsed["auth_algo"] == "SHA256withRSA"
    assert parsed["transmission_time"] == "2026-12-15T10:00:00Z"
    assert call.args[1].endswith("/v1/notifications/verify-webhook-signature")


@pytest.mark.parametrize("status", ["FAILURE", "", "success", None])
def test_verify_false_unless_success(status):
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        req.side_effect = _router(_resp(200, {"verification_status": status}))
        assert (
            client.verify_webhook_signature(
                raw_body=RAW_EVENT, headers=_wh_headers(), webhook_id="WH1"
            )
            is False
        )


def test_verify_with_missing_header_is_false_without_a_request():
    client = HttpPayPalClient()
    headers = _wh_headers()
    del headers["PAYPAL-TRANSMISSION-SIG"]
    with patch("integrations.paypal.client.requests.request") as req:
        assert (
            client.verify_webhook_signature(raw_body=RAW_EVENT, headers=headers, webhook_id="WH1")
            is False
        )
    req.assert_not_called()


def test_verify_paypal_error_raises():
    client = HttpPayPalClient()
    with patch("integrations.paypal.client.requests.request") as req:
        req.side_effect = _router(_error(500))
        with pytest.raises(ServerError):
            client.verify_webhook_signature(
                raw_body=RAW_EVENT, headers=_wh_headers(), webhook_id="WH1"
            )
        req.side_effect = _router(requests.Timeout())
        with pytest.raises(Timeout):
            client.verify_webhook_signature(
                raw_body=RAW_EVENT, headers=_wh_headers(), webhook_id="WH1"
            )


# -- redaction (T44) --------------------------------------------------------------------------


def test_redact_removes_payer_shipping_and_contact_data():
    data = order_json(status="COMPLETED")
    data["purchase_units"][0]["payments"] = {"captures": [completed_capture()]}
    data["payer"]["phone"] = {"phone_number": {"national_number": "3331234567"}}
    data["note"] = "write to jane.doe@example.com please"
    out = redact(data)
    dumped = json.dumps(out)
    for secret in ("mario", "Rossi", "example.com", "Via Roma", "3331234567", "PAYERID123"):
        assert secret.lower() not in dumped.lower()
    assert out["payer"] == REDACTED
    assert out["purchase_units"][0]["shipping"] == REDACTED
    assert out["payment_source"]["paypal"] == {"account_status": "VERIFIED"}
    # business data survives
    assert out["id"] == "ORD0001"
    assert out["purchase_units"][0]["amount"]["value"] == "10.00"
    assert out["purchase_units"][0]["custom_id"] == "attempt-1"
    assert out["purchase_units"][0]["payments"]["captures"][0]["id"] == "CAP0001"


def test_redact_keeps_error_name_and_does_not_mutate_input():
    err = {"name": "UNPROCESSABLE_ENTITY", "debug_id": "d1", "details": [{"issue": "X"}]}
    assert redact(err) == err
    data = order_json(status="COMPLETED")
    before = json.dumps(data, sort_keys=True)
    redact(data)
    assert json.dumps(data, sort_keys=True) == before


DISPUTE = {
    "dispute_id": "PP-D-27803",
    "reason": "MERCHANDISE_OR_SERVICE_NOT_RECEIVED",
    "status": "WAITING_FOR_SELLER_RESPONSE",
    "dispute_amount": {"currency_code": "EUR", "value": "10.00"},
    "disputed_transactions": [
        {
            "seller_transaction_id": "CAP0001",
            "buyer": {"name": "Mario Rossi"},
            "seller": {"name": "NR Gift Shop"},
        }
    ],
    "messages": [{"posted_by": "BUYER", "content": "I am Mario, call 3331234567"}],
    "evidences": [{"evidence_type": "PROOF_OF_FULFILLMENT", "notes": "tracking for Via Roma 1"}],
    "supporting_info": [{"notes": "sent to Mario"}],
    "notes": "write to mario at home",
    "person": {"name": "Mario Rossi", "label": "buyer"},
}


def test_redact_removes_dispute_personal_data():
    out = redact(DISPUTE)
    dumped = json.dumps(out)
    for secret in ("Mario", "Rossi", "Via Roma", "3331234567", "NR Gift Shop", "tracking"):
        assert secret not in dumped
    assert out["person"]["name"] == REDACTED  # a plain string name is personal too
    # the business facts survive
    assert out["dispute_id"] == "PP-D-27803" and out["status"] == "WAITING_FOR_SELLER_RESPONSE"
    assert out["dispute_amount"]["value"] == "10.00"
    assert out["disputed_transactions"][0]["seller_transaction_id"] == "CAP0001"


def test_webhook_event_builder_is_redacted_when_wrapped():
    event = webhook_event_json(
        "PAYMENT.CAPTURE.COMPLETED", {**completed_capture(), "payer": {"email_address": "a@b.it"}}
    )
    assert "a@b.it" not in json.dumps(redact(event))


# -- fake client ------------------------------------------------------------------------------


def test_fake_scripts_call_log_and_reset():
    fake = FakePayPalClient()
    FakePayPalClient.script("get_capture", completed_capture(id="C1"), declined_capture(id="C2"))
    FakePayPalClient.script("capture_order", Declined("no", issue="INSTRUMENT_DECLINED"))
    assert fake.get_capture("C1").status == "COMPLETED"
    assert fake.get_capture("C2").status == "DECLINED"
    with pytest.raises(Declined):
        fake.capture_order("ORD1", request_id="r1")
    assert [c.method for c in FakePayPalClient.calls] == [
        "get_capture",
        "get_capture",
        "capture_order",
    ]
    assert FakePayPalClient.calls_to("capture_order")[0].kwargs == {
        "paypal_order_id": "ORD1",
        "request_id": "r1",
    }
    with pytest.raises(AssertionError, match="nothing scripted"):
        fake.get_capture("C3")
    FakePayPalClient.reset()
    assert FakePayPalClient.calls == []


def test_fake_state_is_shared_between_instances_and_callables_work():
    FakePayPalClient.script_always(
        "get_order", lambda paypal_order_id: order_json(id=paypal_order_id, status="APPROVED")
    )
    FakePayPalClient.script("verify_webhook_signature", True, False)
    a, b = FakePayPalClient(), FakePayPalClient()
    assert a.get_order("O1").status == "APPROVED"
    assert b.get_order("O2").id == "O2"
    assert a.verify_webhook_signature(raw_body=b"{}", headers={}, webhook_id="W") is True
    assert b.verify_webhook_signature(raw_body=b"{}", headers={}, webhook_id="W") is False
    assert len(FakePayPalClient.calls) == 4


def test_fake_create_order_default_and_refund_and_webhook():
    fake = FakePayPalClient()
    order = _create(fake)
    assert order.status == "CREATED"
    assert order.custom_id == "attempt-1"
    assert order.amount == Decimal("10.50")
    FakePayPalClient.script("get_refund", refund_json(id="R1"))
    FakePayPalClient.script("get_webhook", webhook_json())
    assert fake.get_refund("R1").capture_id == "CAP0001"
    assert fake.get_webhook("W").id == "WEBHOOK123"


@pytest.mark.django_db
def test_fake_allows_calls_inside_the_test_case_wrapper():
    FakePayPalClient.script("get_capture", completed_capture())
    assert FakePayPalClient().get_capture("CAP0001").status == "COMPLETED"


@pytest.mark.django_db
def test_fake_refuses_calls_in_an_open_transaction_testcase_mode():
    FakePayPalClient.script("get_capture", completed_capture())
    with transaction.atomic(), pytest.raises(TransactionOpenError):  # T40
        FakePayPalClient().get_capture("CAP0001")
    assert FakePayPalClient.calls == []  # refused before it was logged
    assert FakePayPalClient().get_capture("CAP0001")  # fine again after the block


@pytest.mark.django_db(transaction=True)
def test_fake_refuses_calls_in_an_open_transaction_transactiontestcase_mode():
    FakePayPalClient.script("get_capture", completed_capture(), completed_capture())
    assert FakePayPalClient().get_capture("CAP0001")  # no transaction: allowed
    with transaction.atomic(), pytest.raises(TransactionOpenError):
        FakePayPalClient().get_capture("CAP0001")


@pytest.mark.django_db
def test_fake_refuses_calls_in_a_nested_savepoint():
    with transaction.atomic(), transaction.atomic(), pytest.raises(TransactionOpenError):
        FakePayPalClient().get_order("O1")


def test_event_builder_shape():
    event = webhook_event_json("PAYMENT.CAPTURE.COMPLETED", completed_capture())
    assert event["event_type"] == "PAYMENT.CAPTURE.COMPLETED"
    assert event["resource"]["id"] == "CAP0001"
