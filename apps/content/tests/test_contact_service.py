import logging

import pytest

from apps.content.errors import ContactInvalid
from apps.content.models import ContactMessage
from apps.content.services.contact import submit_contact_message
from apps.notify.models import NotificationOutbox
from apps.notify.rendering import render_email
from apps.shop.models import ShopSettings

pytestmark = pytest.mark.django_db


def test_saves_row_and_one_outbox_row(shop_email, valid_data):
    row = submit_contact_message(**valid_data)
    assert ContactMessage.objects.count() == 1
    box = NotificationOutbox.objects.get()
    assert box.template == "contact_message"
    assert box.to_address == shop_email
    assert box.dedupe_key == f"contact:{row.pk}"
    assert row.ip_key == "k" * 64


def test_blank_shop_email_notifies_every_active_owner(make_user, valid_data):
    ShopSettings.objects.filter(pk=1).update(email="")
    a = make_user("a@example.test", "owner")
    b = make_user("b@example.test", "owner")
    gone = make_user("c@example.test", "owner")
    gone.is_active = False
    gone.save()
    submit_contact_message(**valid_data)
    assert set(NotificationOutbox.objects.values_list("to_user_id", flat=True)) == {a.pk, b.pk}


def test_failure_rolls_back_the_row(monkeypatch, shop_email, valid_data):
    def boom(**_kw):
        raise RuntimeError("down")

    monkeypatch.setattr("apps.content.services.contact.notify", boom)
    with pytest.raises(RuntimeError):
        submit_contact_message(**valid_data)
    assert ContactMessage.objects.count() == 0


@pytest.mark.parametrize(
    "over",
    [
        {"name": "Mario\nRossi"},
        {"name": "  "},
        {"name": "x" * 101},
        {"message": "short"},
        {"message": "x" * 2001},
        {"language": "de"},
        {"phone": "1" * 21},
    ],
)
def test_service_rechecks_rules(shop_email, valid_data, over):
    with pytest.raises(ContactInvalid):
        submit_contact_message(**{**valid_data, **over})
    assert ContactMessage.objects.count() == 0


def test_control_characters_are_stripped(shop_email, valid_data):
    row = submit_contact_message(
        **{
            **valid_data,
            "name": "Ma\x00rio\x07",
            "phone": "+39\x0b055",
            "message": "ciao\x00 a tutti\r\nbye",
        }
    )
    assert row.name == "Mario"
    assert row.phone == "+39055"
    assert row.message == "ciao a tutti\nbye"


def test_html_is_escaped_and_subject_has_no_user_text(shop_email, valid_data):
    row = submit_contact_message(
        **{**valid_data, "name": "<b>Eve</b>", "message": "<script>alert(1)</script> hello"}
    )
    box = NotificationOutbox.objects.get()
    mail = render_email(box.template, box.context, box.language)
    assert "<script>" not in mail.html
    assert "&lt;script&gt;" in mail.html
    assert "&lt;b&gt;Eve" in mail.html
    assert mail.subject == f"Nuovo messaggio dal sito #{row.pk}"
    assert "script" not in mail.subject and "Eve" not in mail.subject
    assert "<script>alert(1)</script> hello" in mail.text  # text part is not HTML


def test_logs_only_the_id(shop_email, valid_data, caplog):
    with caplog.at_level(logging.DEBUG):
        row = submit_contact_message(**valid_data)
    blob = "\n".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    for secret in ("Mario", "mario@example.test", "box regalo", "055 123456", "k" * 64):
        assert secret not in blob
    assert any(getattr(r, "contact_message_id", None) == row.pk for r in caplog.records)
