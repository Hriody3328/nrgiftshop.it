"""`sf.pages` costs one query, and only when it is read (plan-009)."""

import pytest
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.utils import translation

from apps.content.tests.page_helpers import system_page, version_row
from apps.storefront.context_processors import storefront

pytestmark = pytest.mark.django_db


def test_pages_is_lazy_and_one_query(settings):
    version_row(system_page("terms"), 1)
    request = RequestFactory().get("/it/")
    with translation.override("it"):
        with CaptureQueriesContext(connection) as untouched:
            shell = storefront(request)["sf"]
        assert len(untouched) == 0
        with CaptureQueriesContext(connection) as first:
            links = shell.pages
        assert len(first) == 1
        with CaptureQueriesContext(connection) as again:
            assert shell.pages is links
        assert len(again) == 0
    assert links.codes.terms == "terms-v1"
    assert links.codes.privacy == settings.LEGAL_VERSION
    assert links.corporate == "/it/contatti/"
