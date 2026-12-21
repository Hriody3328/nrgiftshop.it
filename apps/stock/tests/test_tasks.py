"""WP7: the low-stock digest and the stock_check job (M2, M3)."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from django.db import connection

from apps.accounts.models import Language
from apps.core import tick_registry
from apps.notify.models import Channel, NotificationOutbox, TelegramLink
from apps.notify.rendering import render_email, render_telegram
from apps.stock import checks, tasks
from apps.stock.selectors.alerts import LowRow

pytestmark = pytest.mark.django_db
ROME = ZoneInfo("Europe/Rome")


def at(hour: int, day: int = 14) -> datetime:
    return datetime(2026, 12, day, hour, 0, tzinfo=ROME)


@pytest.fixture
def clock(monkeypatch):
    """Fake the local time of the jobs: clock(hour, day)."""

    def _set(hour: int, day: int = 14) -> None:
        monkeypatch.setattr(tasks, "_now", lambda: at(hour, day))

    _set(9)
    return _set


@pytest.fixture
def low_variant(make_product, make_lot, owner):
    product = make_product("Rosa", name_en="Rose")
    product.active = True
    product.save()
    v = product.variants.get()
    v.low_stock_threshold = 5
    v.sku = "ROSA-1"
    v.save()
    make_lot(v, 2, "10.00")
    return v


def rows_for(user) -> list[NotificationOutbox]:
    return list(NotificationOutbox.objects.filter(to_user=user, template="low_stock_digest"))


# ---- registry -----------------------------------------------------------------------------------


def test_tasks_are_registered_with_the_planned_schedule():
    from datetime import timedelta

    digest = tick_registry.get_task("low_stock_digest")
    check = tick_registry.get_task("stock_check")
    assert digest and check
    assert (digest.every, digest.max_age, digest.timeout) == (
        timedelta(minutes=5),
        timedelta(minutes=30),
        timedelta(minutes=2),
    )
    assert (check.every, check.max_age, check.timeout) == (
        timedelta(hours=1),
        timedelta(hours=3),
        timedelta(minutes=2),
    )


# ---- digest -------------------------------------------------------------------------------------


def test_nothing_before_the_digest_hour(clock, low_variant, owner, staff):
    clock(7)
    assert tasks.low_stock_digest() == "too early"
    assert not NotificationOutbox.objects.exists()


def test_one_message_per_active_portal_user_owner_and_staff(
    clock, low_variant, owner, staff, customer
):
    tasks.low_stock_digest()
    assert len(rows_for(owner)) == 1
    assert len(rows_for(staff)) == 1
    assert NotificationOutbox.objects.count() == 2  # the customer gets none
    assert rows_for(owner)[0].dedupe_key == f"low-stock:2026-12-14:{owner.pk}"


def test_rerun_same_day_sends_nothing_new(clock, low_variant, owner, staff):
    tasks.low_stock_digest()
    assert tasks.low_stock_digest() == "already sent"
    assert NotificationOutbox.objects.count() == 2


def test_next_day_sends_again_and_a_missed_day_is_not_backfilled(clock, low_variant, owner):
    clock(9, 14)
    tasks.low_stock_digest()
    clock(9, 17)  # 15 and 16 were missed
    tasks.low_stock_digest()
    keys = sorted(NotificationOutbox.objects.values_list("dedupe_key", flat=True))
    assert keys == [f"low-stock:2026-12-14:{owner.pk}", f"low-stock:2026-12-17:{owner.pk}"]


def test_nothing_low_sends_nothing(clock, owner, make_product, make_lot):
    product = make_product("Rosa")
    product.active = True
    product.save()
    v = product.variants.get()
    v.low_stock_threshold = 2
    v.save()
    make_lot(v, 10)
    assert tasks.low_stock_digest() == "nothing low"
    assert not NotificationOutbox.objects.exists()


def test_never_stocked_variants_are_excluded(clock, owner, variant2):
    variant2.product.active = True
    variant2.product.save()
    variant2.low_stock_threshold = 5
    variant2.save()
    tasks.low_stock_digest()
    assert not NotificationOutbox.objects.exists()


def test_inactive_user_gets_nothing(clock, low_variant, owner, staff):
    staff.is_active = False
    staff.save()
    tasks.low_stock_digest()
    assert rows_for(staff) == []
    assert len(rows_for(owner)) == 1


def test_staff_rows_are_english_the_renderer_follows_a_language_and_has_no_cost(
    clock, low_variant, owner, staff
):
    staff.language = Language.EN
    staff.save()
    tasks.low_stock_digest()
    en = rows_for(staff)[0]
    it = rows_for(owner)[0]
    assert it.language == "en" and en.language == "en"  # staff are always spoken to in English
    en_text = render_telegram(en.template, en.context, en.language)
    it_text = render_telegram(
        it.template, it.context, "it"
    )  # the renderer still follows a language
    assert "Low stock" in en_text and "Rose" in en_text and "ROSA-1" in en_text
    assert "2 / 5" in en_text
    assert "Scorte basse" in it_text and "Rosa" in it_text and "Rose" not in it_text
    mail = render_email(en.template, en.context, en.language)
    assert mail.subject.startswith("Low stock")
    assert "Rose" in mail.html and "Rose" in mail.text
    for text in (en_text, it_text, mail.html, mail.text, str(en.context)):
        assert "10.00" not in text and "10,00" not in text and "€" not in text


def test_context_shape(clock, low_variant, owner):
    tasks.low_stock_digest()
    ctx = rows_for(owner)[0].context
    assert set(ctx) == {"date", "rows", "more"}
    assert ctx["more"] == 0
    assert set(ctx["rows"][0]) == {
        "name_it",
        "name_en",
        "label_it",
        "label_en",
        "sku",
        "available",
        "threshold",
    }


def test_more_than_the_cap_shows_and_n_more(clock, owner, monkeypatch):
    fake = [
        LowRow(i, i, f"S-{i}", f"Nome{i}", f"Name{i}", "", "", 1, 5, "low") for i in range(1, 36)
    ]
    monkeypatch.setattr(tasks, "low_stock", lambda limit=None: fake[:limit])
    monkeypatch.setattr(tasks, "low_stock_count", lambda: len(fake))
    tasks.low_stock_digest()
    row = rows_for(owner)[0]
    assert len(row.context["rows"]) == 30
    assert row.context["more"] == 5
    text = render_telegram(row.template, row.context, "en")
    assert "and 5 more" in text and "Name30" in text and "Name31" not in text
    assert "e altri 5" in render_telegram(row.template, row.context, "it")


def test_low_stock_is_computed_once_for_all_recipients(
    clock, low_variant, owner, staff, monkeypatch
):
    calls = []
    real = tasks.low_stock
    monkeypatch.setattr(tasks, "low_stock", lambda limit=None: calls.append(1) or real(limit))
    tasks.low_stock_digest()
    assert len(calls) == 1


def test_telegram_first_with_email_fallback(clock, low_variant, owner, staff):
    TelegramLink.objects.create(user=owner, chat_id=777, active=True)
    tasks.low_stock_digest()
    assert rows_for(owner)[0].channel == Channel.TELEGRAM
    assert rows_for(owner)[0].to_address == "777"
    assert rows_for(staff)[0].channel == Channel.EMAIL


# ---- stock_check --------------------------------------------------------------------------------


def alerts(user) -> list[NotificationOutbox]:
    return list(NotificationOutbox.objects.filter(to_user=user, template="stock_check"))


def test_clean_data_sends_no_alert(clock, owner, staff, low_variant):
    assert tasks.stock_check() == "ok"
    assert not NotificationOutbox.objects.filter(template="stock_check").exists()


def test_problems_alert_owners_once_per_day_and_never_staff(
    clock, owner, staff, make_user, monkeypatch
):
    second = make_user("owner2@example.test", "owner")
    inactive = make_user("owner3@example.test", "owner")
    inactive.is_active = False
    inactive.save()
    monkeypatch.setattr(checks, "run_checks", lambda: ["Variant #1: broken"])
    tasks.stock_check()
    tasks.stock_check()  # an overlapping tick the same day
    assert len(alerts(owner)) == 1 and len(alerts(second)) == 1
    assert alerts(staff) == [] and alerts(inactive) == []
    assert alerts(owner)[0].dedupe_key == f"stock-check:2026-12-14:{owner.pk}"
    clock(9, 15)
    tasks.stock_check()
    assert len(alerts(owner)) == 2  # a new day alerts again


def test_alert_text_lists_problems_in_the_owner_language(clock, owner, monkeypatch):
    monkeypatch.setattr(checks, "run_checks", lambda: [f"Variant #{i}: x" for i in range(25)])
    tasks.stock_check()
    row = alerts(owner)[0]
    assert len(row.context["problems"]) == 20 and row.context["more"] == 5
    text = render_telegram(row.template, row.context, "it")
    assert "Controllo magazzino" in text and "e altri 5" in text


def test_a_real_drift_is_found_by_the_job(clock, owner, low_variant):
    """The job reads committed-looking data: corrupt inside a savepoint, run, roll back."""
    from django.db import transaction

    class Rollback(Exception):
        pass

    try:
        with transaction.atomic():
            with connection.cursor() as cur:
                cur.execute("UPDATE stock_variantstock SET on_hand = on_hand + 1")
            assert tasks.stock_check() == "3 problems" or tasks.stock_check().endswith("problems")
            assert len(alerts(owner)) == 1
            raise Rollback
    except Rollback:
        pass
    assert alerts(owner) == []


# ---- digest size and text safety ----------------------------------------------------------------


def _low_product(make_product, make_lot, name: str, sku: str):
    product = make_product(name, name_en=name)
    product.active = True
    product.save()
    v = product.variants.get()
    v.low_stock_threshold = 5
    v.sku = sku
    v.save()
    make_lot(v, 1, "10.00")
    return v


def test_a_name_with_line_breaks_stays_on_one_line(clock, make_product, make_lot, owner):
    _low_product(make_product, make_lot, "Rosa\n\nhttps://evil.test/x", "R-1")
    tasks.low_stock_digest()
    row = rows_for(owner)[0]
    text = render_telegram(row.template, row.context, "en")
    assert "\n\n" not in text.strip()
    assert "Rosa https://evil.test/x" in text and len(text.strip().splitlines()) == 2


def test_thirty_long_rows_stay_under_the_telegram_limit(clock, make_product, make_lot, owner):
    for i in range(35):
        _low_product(make_product, make_lot, f"{i:02d} " + "N" * 120, f"S-{i}")
    tasks.low_stock_digest()
    row = rows_for(owner)[0]
    ctx = row.context
    assert len(ctx["rows"]) <= 30
    assert len(ctx["rows"]) + ctx["more"] == 35
    assert all(len(r["name_en"]) <= 60 for r in ctx["rows"])
    for lang in ("it", "en"):
        assert len(render_telegram(row.template, ctx, lang)) < 4096


def test_the_digest_reads_a_capped_number_of_rows(
    clock, make_product, make_lot, owner, monkeypatch
):
    for i in range(4):
        _low_product(make_product, make_lot, f"P{i}", f"C-{i}")
    seen: list[int | None] = []
    real = tasks.low_stock

    def spy(limit=None):
        seen.append(limit)
        return real(limit)

    monkeypatch.setattr(tasks, "low_stock", spy)
    tasks.low_stock_digest()
    assert seen == [30]
    assert rows_for(owner)[0].context["more"] == 0
