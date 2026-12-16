"""Typed errors of the payments services. WP5 maps them to HTTP: `status` is the code to send,
`code` goes into the JSON body, `restart` tells the PayPal SDK to restart the flow."""


class PaymentsError(Exception):
    status = 409
    code = "error"
    restart = False

    def __init__(self, message: str = "", *, code: str | None = None, restart: bool | None = None):
        super().__init__(message or code or self.code)
        if code is not None:
            self.code = code
        if restart is not None:
            self.restart = restart


class OrderNotFound(PaymentsError):
    """No such order or attempt, or the caller may not pay it (S12). 404, nothing else leaks."""

    status = 404
    code = "not_found"


class AttemptRefused(PaymentsError):
    """A purpose rule refused the attempt (§API). `code`: nothing_due, wrong_purpose,
    not_payable, payment_in_progress, expired, review. 409, PayPal was not called."""


class AttemptConflict(PaymentsError):
    """The attempt is not in a state that allows this (voided, expired, not approved...). 409"""

    code = "attempt_closed"


class RestartRequired(PaymentsError):
    """The amount or order changed under the attempt: it was voided, start again. 409"""

    code = "restart"
    restart = True


class PaymentDeclined(PaymentsError):
    """PayPal declined the capture. `restart` is True for INSTRUMENT_DECLINED (the SDK restarts
    with another funding source). 402"""

    status = 402
    code = "declined"


class ServiceUnavailable(PaymentsError):
    """PayPal did not answer (create call). Nothing was approved. 503"""

    status = 503
    code = "unavailable"


class WebhookRejected(PaymentsError):
    """The webhook failed a cheap check or its signature (nothing stored). View: 400."""

    status = 400
    code = "rejected"


class WebhookVerifyUnavailable(PaymentsError):
    """PayPal's verify call failed (error, timeout, not configured): nothing was stored, so
    PayPal must retry. View: 500."""

    status = 500
    code = "verify_unavailable"
