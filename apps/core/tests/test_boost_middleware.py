"""HtmxBoostMiddleware (D0011): boosted clicks are page loads, fragments stay fragments."""

from django.http import HttpRequest, HttpResponse
from django.test import RequestFactory
from django.utils.cache import patch_vary_headers

from apps.core.middleware import HtmxBoostMiddleware


def _view(request: HttpRequest) -> HttpResponse:
    """Answers like the list views: rows for htmx, the page otherwise; varies on HX-Request."""
    body = "rows" if request.headers.get("HX-Request") == "true" else "page"
    response = HttpResponse(body)
    response["X-Boosted-Seen"] = str(request.htmx_boosted)  # type: ignore[attr-defined]
    patch_vary_headers(response, ("HX-Request",))
    return response


def _plain_view(request: HttpRequest) -> HttpResponse:
    return HttpResponse("page")


def test_boosted_request_is_rendered_as_a_full_page() -> None:
    request = RequestFactory().get(
        "/portal/orders/", HTTP_HX_REQUEST="true", HTTP_HX_BOOSTED="true"
    )
    request.headers  # noqa: B018 - warm the cached headers, as earlier middleware may do
    response = HtmxBoostMiddleware(_view)(request)
    assert response.content == b"page"
    assert response["X-Boosted-Seen"] == "True"
    assert "HTTP_HX_REQUEST" not in request.META


def test_fragment_request_still_gets_the_fragment() -> None:
    request = RequestFactory().get("/portal/orders/?q=x", HTTP_HX_REQUEST="true")
    response = HtmxBoostMiddleware(_view)(request)
    assert response.content == b"rows"
    assert response["X-Boosted-Seen"] == "False"


def test_plain_request_is_untouched() -> None:
    request = RequestFactory().get("/portal/orders/")
    response = HtmxBoostMiddleware(_view)(request)
    assert response.content == b"page"
    assert response["X-Boosted-Seen"] == "False"


def test_response_that_varies_on_hx_request_also_varies_on_hx_boosted() -> None:
    response = HtmxBoostMiddleware(_view)(RequestFactory().get("/portal/orders/"))
    vary = {v.strip().lower() for v in response["Vary"].split(",")}
    assert {"hx-request", "hx-boosted"} <= vary


def test_response_without_hx_vary_gets_no_extra_vary() -> None:
    response = HtmxBoostMiddleware(_plain_view)(RequestFactory().get("/", HTTP_HX_BOOSTED="true"))
    assert "Vary" not in response or "hx-boosted" not in response["Vary"].lower()


BOOSTED = {"HTTP_HX_REQUEST": "true", "HTTP_HX_BOOSTED": "true"}


def _redirect_to(location: str):
    def view(request: HttpRequest) -> HttpResponse:
        response = HttpResponse(status=303)
        response["Location"] = location
        return response

    return view


def test_boosted_post_answered_in_place_keeps_the_address() -> None:
    """A POST-only URL in the history would fail on Back or reload: htmx must not push it."""
    request = RequestFactory().post("/portal/orders/X/act/", **BOOSTED)
    response = HtmxBoostMiddleware(_plain_view)(request)
    assert response["HX-Push-Url"] == "false"


def test_boosted_get_and_redirects_push_as_usual() -> None:
    get = HtmxBoostMiddleware(_plain_view)(RequestFactory().get("/portal/", **BOOSTED))
    assert "HX-Push-Url" not in get
    post = RequestFactory().post("/portal/orders/X/act/", **BOOSTED)
    redirect = HtmxBoostMiddleware(_redirect_to("/portal/orders/X/"))(post)
    assert "HX-Push-Url" not in redirect
    plain_post = HtmxBoostMiddleware(_plain_view)(RequestFactory().post("/portal/x/"))
    assert "HX-Push-Url" not in plain_post


def test_redirect_anchor_travels_in_a_short_cookie() -> None:
    post = RequestFactory().post("/portal/orders/X/act/", **BOOSTED)
    response = HtmxBoostMiddleware(_redirect_to("/portal/orders/X/#pay"))(post)
    cookie = response.cookies["nav-anchor"]
    assert cookie.value == "pay"
    assert int(cookie["max-age"]) <= 10 and cookie["samesite"] == "Lax"


def test_no_anchor_cookie_for_odd_anchors_or_plain_requests() -> None:
    post = RequestFactory().post("/portal/x/", **BOOSTED)
    odd = HtmxBoostMiddleware(_redirect_to("/portal/x/#a%22onload"))(post)
    assert "nav-anchor" not in odd.cookies
    plain = HtmxBoostMiddleware(_redirect_to("/portal/x/#pay"))(RequestFactory().post("/x/"))
    assert "nav-anchor" not in plain.cookies
