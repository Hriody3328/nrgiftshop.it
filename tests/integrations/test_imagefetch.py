from unittest.mock import MagicMock, patch

import pytest
import requests

from integrations.imagefetch.client import TIMEOUT, RequestsImageFetcher
from integrations.imagefetch.protocol import ImageFetchError

URL = "https://images.unsplash.com/photo-1?fm=jpg"


def _response(status=200, chunks=(b"abc", b"def"), headers=None):
    resp = MagicMock()
    resp.status_code = status
    resp.headers = headers or {}
    resp.iter_content.return_value = iter(chunks)
    resp.__enter__.return_value = resp
    return resp


@pytest.fixture
def fetcher():
    return RequestsImageFetcher(allowed_hosts=["images.unsplash.com"], max_bytes=10)


def test_success_streams_without_redirects(fetcher):
    with patch("integrations.imagefetch.client.requests.get", return_value=_response()) as get:
        assert fetcher.fetch(URL) == b"abcdef"
    kwargs = get.call_args.kwargs
    assert kwargs["allow_redirects"] is False
    assert kwargs["stream"] is True
    assert kwargs["timeout"] == TIMEOUT == (5, 20)


@pytest.mark.parametrize(
    "url",
    [
        "http://images.unsplash.com/photo-1",
        "https://evil.example.com/photo-1",
        "https://images.unsplash.com.evil.example/photo-1",
        "https://user:pw@images.unsplash.com/photo-1",
        "ftp://images.unsplash.com/photo-1",
    ],
)
def test_bad_urls_are_refused_before_any_request(fetcher, url):
    with (
        patch("integrations.imagefetch.client.requests.get") as get,
        pytest.raises(ImageFetchError),
    ):
        fetcher.fetch(url)
    get.assert_not_called()


def test_redirect_is_an_error(fetcher):
    with (
        patch("integrations.imagefetch.client.requests.get", return_value=_response(302)),
        pytest.raises(ImageFetchError),
    ):
        fetcher.fetch(URL)


def test_oversize_by_header_and_by_stream(fetcher):
    big_header = _response(headers={"Content-Length": "999"})
    with (
        patch("integrations.imagefetch.client.requests.get", return_value=big_header),
        pytest.raises(ImageFetchError),
    ):
        fetcher.fetch(URL)
    big_body = _response(chunks=(b"x" * 8, b"x" * 8))
    with (
        patch("integrations.imagefetch.client.requests.get", return_value=big_body),
        pytest.raises(ImageFetchError),
    ):
        fetcher.fetch(URL)


@pytest.mark.parametrize("exc", [requests.Timeout, requests.ConnectionError])
def test_network_errors_become_image_fetch_error(fetcher, exc):
    with (
        patch("integrations.imagefetch.client.requests.get", side_effect=exc("boom")),
        pytest.raises(ImageFetchError),
    ):
        fetcher.fetch(URL)


def test_default_settings_are_used():
    f = RequestsImageFetcher()
    assert f.allowed_hosts == {"images.unsplash.com"}
    assert f.max_bytes == 12 * 1024 * 1024
