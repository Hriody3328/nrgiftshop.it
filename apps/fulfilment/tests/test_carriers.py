"""T24: carrier links."""

import pytest

from apps.fulfilment.carriers import CARRIERS, tracking_url


def test_every_template_is_https_and_has_the_number():
    for key, info in CARRIERS.items():
        if info.url_template is not None:
            assert info.url_template.startswith("https://"), key
            assert "{number}" in info.url_template, key


def test_other_has_no_link_and_unknown_or_empty_is_blank():
    assert tracking_url("other", "ABC-1234") == ""
    assert tracking_url("nope", "ABC-1234") == ""
    assert tracking_url("brt", "") == ""


@pytest.mark.parametrize("key", [k for k, v in CARRIERS.items() if v.url_template])
def test_the_number_is_quoted(key):
    url = tracking_url(key, "A B/C?x=1&y#z")
    assert "A B" not in url and "/C?" not in url.split("=")[-1]
    assert "A%20B%2FC%3Fx%3D1%26y%23z" in url
