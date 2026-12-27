"""Publish, History, the version view, Restore, Withdraw and Delete (plan-009 slice B: AC6, AC7,
AC15, AC16)."""

# ruff: noqa: F403

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.content.page_models import Page, PageKind, PageVersion
from apps.content.tests.page_helpers import (
    draft,
    ensure_system_pages,
    make_custom,
    publish,
    publish_system,
    system_page,
)

from .stock_fixtures import *

pytestmark = pytest.mark.django_db
FMT = "%Y-%m-%dT%H:%M"


@pytest.fixture(autouse=True)
def pages_seeded(db):
    ensure_system_pages()


def url(name: str, **kw) -> str:
    return reverse(f"portal:{name}", kwargs=kw)


def later(days: int) -> str:
    return timezone.localtime(timezone.now() + timedelta(days=days)).strftime(FMT)


def stamp(page) -> str:
    page.refresh_from_db()
    return page.updated_at.isoformat()


def publish_post(client, page, **over):
    data = {"loaded_at": stamp(page), "effective_from": "", **over}
    return client.post(url("page_publish", page_id=page.pk), data)


def test_confirm_page_for_terms(owner_client, owner):
    page = draft(owner, system_page("terms"), body_it="<p>BOZZA - da controllare [boh]</p>")
    response = owner_client.get(url("page_publish", page_id=page.pk))
    markup = response.content.decode()
    assert response.status_code == 200
    assert "terms-v1" in markup and 'type="datetime-local"' in markup
    assert "customers must accept version 1 at checkout" in markup
    assert "DRAFT / BOZZA note" in markup and "Unknown live field: [boh]" in markup
    assert "English text is empty" in markup


def test_confirm_page_of_a_custom_page_has_no_checkout_sentence(owner_client, owner):
    page = make_custom(owner)
    markup = owner_client.get(url("page_publish", page_id=page.pk)).content.decode()
    assert "at checkout" not in markup


def test_publish_now_and_nothing_changed(owner_client, owner):
    page = make_custom(owner)
    response = publish_post(owner_client, page)
    assert response.status_code == 303
    assert "Version 1 is live." in owner_client.get(response["Location"]).content.decode()
    again = publish_post(owner_client, page)
    assert again.status_code == 409 and "Nothing changed since version 1" in again.content.decode()


def test_schedule_and_the_replace_warning(owner_client, owner):
    page = make_custom(owner)
    response = publish_post(owner_client, page, effective_from=later(3))
    assert response.status_code == 303
    assert "goes live on" in owner_client.get(response["Location"]).content.decode()
    markup = owner_client.get(url("page_publish", page_id=page.pk)).content.decode()
    assert "Version 1 starts on" in markup and "will replace this one then" in markup


def test_scheduled_note_follows_the_posted_date(owner_client, owner):
    page = make_custom(owner)
    publish(owner, page, timezone.now() + timedelta(days=3))

    def warned(days: int) -> str:
        # nothing changed: a 409 that shows the warnings for the posted date
        response = publish_post(owner_client, page, effective_from=later(days))
        assert response.status_code == 409
        return " ".join(response.context["warnings"])

    assert "will replace this one then" in warned(1)
    assert "will show until this one starts" in warned(9)


def test_stale_publish_stays_refused(owner_client, owner):
    page = make_custom(owner)
    seen = stamp(page)
    draft(owner, page, body_it="<p>Mai visto</p>", slug=page.slug)
    address = url("page_publish", page_id=page.pk)
    response = owner_client.post(address, {"loaded_at": seen, "effective_from": ""})
    for _ in range(2):
        markup = response.content.decode()
        assert response.status_code == 409 and response.context["loaded_at"] == seen
        assert "Review the new draft" in markup and ">Publish</button>" not in markup
        again = {"loaded_at": response.context["loaded_at"], "effective_from": ""}
        response = owner_client.post(address, again)
    assert response.status_code == 409 and not PageVersion.objects.exists()


def test_bad_date_keeps_the_posted_stamp(owner_client, owner):
    page = make_custom(owner)
    seen = stamp(page)
    draft(owner, page, body_it="<p>Mai visto</p>", slug=page.slug)
    address = url("page_publish", page_id=page.pk)
    response = owner_client.post(address, {"loaded_at": seen, "effective_from": "soon"})
    assert response.status_code == 422 and response.context["loaded_at"] == seen


def test_stale_restore_stays_refused(owner_client, owner):
    page = make_custom(owner, body_it="<p>Vecchio</p>")
    publish(owner, page)
    seen = stamp(page)
    draft(owner, page, body_it="<p>Mai visto</p>", slug=page.slug)
    address = url("page_version_restore", page_id=page.pk, number=1)
    response = owner_client.post(address, {"loaded_at": seen})
    for _ in range(2):
        markup = response.content.decode()
        assert response.status_code == 409 and response.context["loaded_at"] == seen
        assert "Review the new draft" in markup and "Copy into draft</button>" not in markup
        response = owner_client.post(address, {"loaded_at": response.context["loaded_at"]})
    page.refresh_from_db()
    assert response.status_code == 409 and "Mai visto" in page.body_it


def test_publish_refusals(owner_client, owner):
    page = system_page("shipping")
    missing = publish_post(owner_client, page)
    assert missing.status_code == 422 and "Write the Italian title." in missing.content.decode()
    page = make_custom(owner)
    assert publish_post(owner_client, page, effective_from=later(800)).status_code == 422
    assert publish_post(owner_client, page, effective_from="soon").status_code == 422
    assert publish_post(owner_client, page, loaded_at="x").status_code == 409
    assert not PageVersion.objects.exists()


def test_history_and_built_in_row(owner_client, owner):
    page = system_page("privacy")
    markup = owner_client.get(url("page_history", page_id=page.pk)).content.decode()
    assert "Built-in text" in markup and "legal-2026-12-v0, contact-2026-12-v0" in markup
    publish_system(owner, "privacy")
    publish_system(owner, "privacy", timezone.now() + timedelta(days=2), body_it="<p>Nuovo</p>")
    response = owner_client.get(url("page_history", page_id=page.pk))
    assert [r["state"] for r in response.context["rows"]] == ["scheduled", "live"]
    markup = response.content.decode()
    assert url("page_version_withdraw", page_id=page.pk, number=2) in markup
    assert url("page_version_withdraw", page_id=page.pk, number=1) not in markup


def test_version_view_and_restore(owner_client, owner):
    page = make_custom(owner, body_it="<p>Vecchio</p>", body_en="<p>Old</p>")
    publish(owner, page)
    draft(owner, page, body_it="<p>Nuovo</p>", slug=page.slug)
    address = url("page_version", page_id=page.pk, number=1)
    markup = owner_client.get(address).content.decode()
    assert "Vecchio" in markup and 'sandbox="allow-same-origin"' in markup
    assert "Old" in owner_client.get(address, {"lang": "en"}).content.decode()
    restore = url("page_version_restore", page_id=page.pk, number=1)
    stale = owner_client.post(restore, {"loaded_at": "x"})
    assert stale.status_code == 409 and "changed since you opened it" in stale.content.decode()
    done = owner_client.post(restore, {"loaded_at": stamp(page)})
    assert done.status_code == 303 and done["Location"] == url("page_edit", page_id=page.pk)
    page.refresh_from_db()
    assert "Vecchio" in page.body_it
    assert owner_client.get(url("page_version", page_id=page.pk, number=7)).status_code == 404


def test_withdraw(owner_client, owner):
    page = make_custom(owner)
    publish(owner, page, timezone.now() + timedelta(days=2))
    address = url("page_version_withdraw", page_id=page.pk, number=1)
    assert "Withdraw scheduled version 1?" in owner_client.get(address).content.decode()
    response = owner_client.post(address)
    assert response.status_code == 303
    assert response["Location"] == url("page_history", page_id=page.pk)
    assert PageVersion.objects.get().withdrawn_at is not None
    assert owner_client.post(address).status_code == 409
    assert owner_client.get(address).status_code == 303
    missing = url("page_version_withdraw", page_id=page.pk, number=9)
    assert owner_client.post(missing).status_code == 404


def test_delete_custom_page(owner_client, owner):
    page = make_custom(owner)
    publish(owner, page)
    address = url("page_delete", page_id=page.pk)
    assert "Delete this page?" in owner_client.get(address).content.decode()
    response = owner_client.post(address)
    assert response.status_code == 303 and response["Location"] == url("pages")
    assert not Page.objects.filter(kind=PageKind.CUSTOM).exists()


def test_a_shop_page_cannot_be_deleted(owner_client):
    page = system_page("faq")
    address = url("page_delete", page_id=page.pk)
    for method in (owner_client.get, owner_client.post):
        response = method(address)
        assert response.status_code == 303
    assert "cannot be deleted" in owner_client.get(response["Location"]).content.decode()
    assert Page.objects.filter(pk=page.pk).exists()
