"""core.E001 (fake PDF renderer outside the tests) and portal.W001 (engine cannot load)."""

import pytest
from django.core.checks import Tags, run_checks

from apps.core.checks import check_pdf_renderer

WEASY = "integrations.pdf.weasy.WeasyPdfRenderer"


def test_the_fake_is_allowed_in_the_tests():
    assert check_pdf_renderer(None) == []


def test_the_fake_outside_the_tests_is_an_error(settings):
    settings.PDF_FAKE_ALLOWED = False
    assert [e.id for e in check_pdf_renderer(None)] == ["core.E001"]


def test_the_real_renderer_is_not_an_error(settings):
    settings.PDF_RENDERER = WEASY
    settings.PDF_FAKE_ALLOWED = False
    assert check_pdf_renderer(None) == []


def _ids(*, deploy: bool) -> set[str]:
    found = run_checks(tags=[Tags.security], include_deployment_checks=deploy)
    return {message.id for message in found if str(message.id).startswith(("core.", "portal."))}


@pytest.mark.django_db
def test_an_engine_that_cannot_load_warns_on_deploy_checks_only(settings, monkeypatch):
    settings.PDF_RENDERER = WEASY
    monkeypatch.setattr(f"{WEASY}.available", lambda self: False)
    assert "portal.W001" in _ids(deploy=True)
    assert "portal.W001" not in _ids(deploy=False)


@pytest.mark.django_db
def test_a_loadable_engine_does_not_warn(settings, monkeypatch):
    settings.PDF_RENDERER = WEASY
    monkeypatch.setattr(f"{WEASY}.available", lambda self: True)
    assert "portal.W001" not in _ids(deploy=True)


@pytest.mark.django_db
def test_a_misspelt_renderer_warns_instead_of_crashing(settings):
    settings.PDF_RENDERER = "integrations.pdf.weasy.NoSuchRenderer"
    assert "portal.W001" in _ids(deploy=True)
