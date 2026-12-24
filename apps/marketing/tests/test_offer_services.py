"""OT11: create / update / end now / delete / duplicate (OF3-OF6, OF22, OF23, OF28-OF30, A1-A4,
A12, A13, A16, A19)."""

import io
import re
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from PIL import Image

from apps.accounts.actors import SYSTEM
from apps.audit.models import ActivityLog
from apps.marketing import errors
from apps.marketing.models import Offer, OfferLine, OfferUse
from apps.marketing.services import offers
from apps.marketing.services.offers import LineInput, OfferInput
from apps.marketing.tests.offer_helpers import line, make_offer
from apps.orders.tests.svc import place, stock_up

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


def base(*lines, **over) -> OfferInput:
    now = timezone.now()
    values = {
        "title_it": "Natale",
        "title_en": "Christmas",
        "starts_at": now + timedelta(days=1),
        "ends_at": now + timedelta(days=3),
    }
    values.update(over)
    return OfferInput(lines=tuple(lines), **values)


def png() -> io.BytesIO:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(out, format="PNG")
    out.seek(0)
    return out


def same_as(offer: Offer, *lines, **over) -> OfferInput:
    """The form re-posting the offer as stored."""
    values = {
        "title_it": offer.title_it,
        "title_en": offer.title_en,
        "slug": offer.slug,
        "starts_at": offer.starts_at,
        "ends_at": offer.ends_at,
    }
    values.update(over)
    return OfferInput(lines=tuple(lines), **values)


# --- create -----------------------------------------------------------------------------------
def test_create_writes_the_offer_its_lines_and_an_audit_row_without_pii(owner, stocked):
    o = offers.create_offer(actor=owner, data=base(line(stocked, qty=5)))
    assert o.slug == "christmas" and o.created_by_id == owner.pk and o.priority == 0
    ol = o.lines.get()
    assert (ol.variant_id, ol.product_id, ol.offer_qty, ol.reserved_qty, ol.sold_qty) == (
        stocked.pk, stocked.product_id, 5, 0, 0,
    )  # fmt: skip
    assert (ol.starts_at, ol.ends_at, ol.updated_at) == (o.starts_at, o.ends_at, o.updated_at)
    log = ActivityLog.objects.get(action="marketing.offer.created")
    assert log.data == {"offer_id": o.pk, "slug": "christmas", "lines": 1}


def test_slugs_are_made_unique_and_an_explicit_slug_must_be_free(owner, stocked, variant2):
    stock_up(owner, variant2, 5)
    a = offers.create_offer(actor=owner, data=base(line(stocked)))
    b = offers.create_offer(actor=owner, data=base(line(variant2)))
    assert (a.slug, b.slug) == ("christmas", "christmas-2")
    with pytest.raises(errors.ValidationFailed) as exc:
        offers.create_offer(actor=owner, data=base(line(stocked), slug="christmas"))
    assert "slug" in exc.value.errors


def test_create_is_owner_only_and_rechecks_a_fresh_actor(owner, staff, stocked):
    with pytest.raises(errors.PermissionDeniedError):
        offers.create_offer(actor=staff, data=base(line(stocked)))
    type(owner).objects.filter(pk=owner.pk).update(is_active=False)
    with pytest.raises(errors.PermissionDeniedError):
        offers.create_offer(actor=owner, data=base(line(stocked)))
    assert Offer.objects.count() == 0
    type(owner).objects.filter(pk=owner.pk).update(is_active=True)
    assert offers.create_offer(actor=SYSTEM, data=base(line(stocked))).created_by_id is None


@pytest.mark.parametrize(
    "over,field",
    [
        ({"title_it": ""}, "title_it"),
        ({"title_it": "x" * 121}, "title_it"),
        ({"subtitle_it": "x" * 161}, "subtitle_it"),
        ({"ends_at": None}, "ends_at"),
        ({"ends_at": timezone.now() - timedelta(hours=1)}, "ends_at"),
        ({"starts_at": timezone.now() + timedelta(days=5)}, "ends_at"),  # end before start
        ({"slug": "Bad Slug"}, "slug"),
        ({"max_qty_per_order": 0}, "max_qty_per_order"),
        ({"priority": 99999}, "priority"),
    ],
)
def test_validation_is_422_and_writes_nothing(owner, stocked, over, field):
    with pytest.raises(errors.ValidationFailed) as exc:
        offers.create_offer(actor=owner, data=base(line(stocked), **over))
    assert field in exc.value.errors and exc.value.status == 422
    assert Offer.objects.count() == 0 and OfferLine.objects.count() == 0


@pytest.mark.parametrize(
    "ln,key",
    [
        (("pct", "0", 5), "value"),
        (("pct", "100", 5), "value"),
        (("amount", "0", 5), "value"),
        (("amount", "25.00", 5), "value"),  # the price would be 0.00
        (("amount", "30.00", 5), "value"),  # below zero
        (("fixed", "25.00", 5), "value"),  # not below the price
        (("fixed", "0.00", 5), "value"),
        (("bogus", "5", 5), "value"),
        (("pct", "20", 0), "qty"),
        (("pct", "20", 21), "qty"),  # more than the 20 in stock (OF4)
    ],
)
def test_line_rules_name_the_field(owner, stocked, ln, key):
    kind, value, qty = ln
    bad = LineInput(stocked.pk, kind, D(value), qty)
    with pytest.raises(errors.ValidationFailed) as exc:
        offers.create_offer(actor=owner, data=base(bad))
    expected = f"p{stocked.product_id}_value" if key == "value" else f"v{stocked.pk}_qty"
    assert expected in exc.value.errors


def test_no_lines_and_unknown_or_inactive_or_unpriced_variants_are_refused(
    owner, stocked, variant2
):
    with pytest.raises(errors.ValidationFailed) as exc:
        offers.create_offer(actor=owner, data=base())
    assert "lines" in exc.value.errors
    with pytest.raises(errors.ValidationFailed) as exc:
        offers.create_offer(actor=owner, data=base(LineInput(999999, "pct", D("10"), 1)))
    assert "v999999_on" in exc.value.errors
    type(variant2).objects.filter(pk=variant2.pk).update(active=False)
    with pytest.raises(errors.ValidationFailed) as exc:
        offers.create_offer(actor=owner, data=base(line(variant2)))
    assert f"v{variant2.pk}_on" in exc.value.errors
    with pytest.raises(errors.ValidationFailed) as exc:
        offers.create_offer(actor=owner, data=base(line(stocked), line(stocked)))
    assert "lines" in exc.value.errors


def test_a_start_in_the_past_means_now(owner, stocked):
    now = timezone.now()
    o = offers.create_offer(
        actor=owner, data=base(line(stocked), starts_at=now - timedelta(days=3))
    )
    assert o.starts_at >= now and o.starts_at <= timezone.now()


# --- overlap (OF5, A4) ------------------------------------------------------------------------
def test_overlap_names_the_clashing_offer_and_the_dates(owner, stocked):
    offers.create_offer(actor=owner, data=base(line(stocked)))
    with pytest.raises(errors.ValidationFailed) as exc:
        offers.create_offer(actor=owner, data=base(line(stocked), title_en="Other"))
    [msg] = exc.value.errors[f"v{stocked.pk}_on"]
    assert "already in" in msg and msg.params["offer"] == "Christmas"


def test_back_to_back_offers_do_not_overlap(owner, stocked):
    first = base(line(stocked))
    offers.create_offer(actor=owner, data=first)
    second = base(
        line(stocked),
        title_en="After",
        starts_at=first.ends_at,
        ends_at=first.ends_at + timedelta(days=1),
    )
    assert offers.create_offer(actor=owner, data=second).lines.count() == 1


def test_one_product_is_in_one_offer_at_a_time(owner, make_product):
    from apps.catalogue.models import OptionValue, ProductOption

    p = make_product("Cesto")
    v1 = p.variants.get()
    option = ProductOption.objects.create(product=p, position=1, name_it="Taglia")
    small, large = (OptionValue.objects.create(option=option, value_it=n) for n in ("S", "L"))
    type(v1).objects.filter(pk=v1.pk).update(value1=small)
    v2 = type(v1).objects.create(
        product=p, sku="NR-99001", price=D("30.00"), active=True, value1=large
    )
    stock_up(owner, v1, 5)
    stock_up(owner, v2, 5)
    offers.create_offer(actor=owner, data=base(line(v1)))
    with pytest.raises(errors.ValidationFailed) as exc:
        offers.create_offer(actor=owner, data=base(line(v2), title_en="Other"))
    assert f"v{v2.pk}_on" in exc.value.errors
    # two variants of one product in the SAME offer are fine (the exclusion has `offer <>`)
    later = base(
        line(v1), line(v2), title_en="Both",
        starts_at=timezone.now() + timedelta(days=10), ends_at=timezone.now() + timedelta(days=12),
    )  # fmt: skip
    assert offers.create_offer(actor=owner, data=later).lines.count() == 2


def test_the_constraints_are_the_net_when_the_pre_check_is_bypassed(owner, stocked):
    a = offers.create_offer(actor=owner, data=base(line(stocked)))
    b = offers.create_offer(
        actor=owner,
        data=base(
            line(stocked),
            title_en="Later",
            starts_at=a.ends_at,
            ends_at=a.ends_at + timedelta(days=1),
        ),
    )
    from django.db import IntegrityError, transaction

    with pytest.raises(IntegrityError), transaction.atomic():
        OfferLine.objects.filter(offer=b).update(starts_at=a.starts_at)  # now overlaps `a`
    with pytest.raises(IntegrityError), transaction.atomic():
        OfferLine.objects.filter(offer=b).update(reserved_qty=99)  # CHECK reserved + sold <= qty


# --- update -----------------------------------------------------------------------------------
def test_update_a_scheduled_offer_moves_dates_lines_and_every_stamp(owner, stocked, variant2):
    stock_up(owner, variant2, 10)
    o = offers.create_offer(actor=owner, data=base(line(stocked), line(variant2)))
    old = {ln.variant_id: ln.updated_at for ln in o.lines.all()}
    new_start = o.starts_at + timedelta(days=1)
    new_end = o.ends_at + timedelta(days=2)
    data = same_as(
        o, line(stocked, qty=7, value="30"), line(variant2), starts_at=new_start, ends_at=new_end
    )
    u = offers.update_offer(o.pk, actor=owner, loaded_at=o.updated_at, data=data)
    assert u.ends_at == new_end
    assert u.starts_at.replace(microsecond=0) == new_start.replace(microsecond=0)
    rows = {ln.variant_id: ln for ln in u.lines.all()}
    assert rows[stocked.pk].offer_qty == 7 and rows[stocked.pk].value == D("30.00")
    for ln in rows.values():  # A12: every line moved, windows copied (OF6)
        assert ln.updated_at > old[ln.variant_id]
        assert (ln.starts_at, ln.ends_at) == (u.starts_at, u.ends_at)
    assert ActivityLog.objects.filter(action="marketing.offer.updated").count() == 1


def test_update_with_no_change_writes_nothing(owner, stocked):
    o = offers.create_offer(actor=owner, data=base(line(stocked)))
    u = offers.update_offer(
        o.pk, actor=owner, loaded_at=o.updated_at, data=same_as(o, line(stocked))
    )
    assert u.updated_at == o.updated_at
    assert not ActivityLog.objects.filter(action="marketing.offer.updated").exists()


def test_title_only_edit_leaves_the_line_stamps_alone(owner, stocked):
    o = offers.create_offer(actor=owner, data=base(line(stocked)))
    stamp = o.lines.get().updated_at
    offers.update_offer(
        o.pk, actor=owner, loaded_at=o.updated_at,
        data=same_as(o, line(stocked), title_it="Nuovo", priority=3),
    )  # fmt: skip
    assert o.lines.get().updated_at == stamp
    o.refresh_from_db()
    assert o.title_it == "Nuovo" and o.priority == 3


def test_stale_guard_409(owner, stocked):
    o = offers.create_offer(actor=owner, data=base(line(stocked)))
    offers.update_offer(
        o.pk, actor=owner, loaded_at=o.updated_at, data=same_as(o, line(stocked), title_it="A")
    )
    with pytest.raises(errors.StaleOffer) as exc:
        offers.update_offer(
            o.pk, actor=owner, loaded_at=o.updated_at, data=same_as(o, line(stocked), title_it="B")
        )
    assert exc.value.status == 409


def test_a_running_offer_keeps_its_start_and_slug_but_takes_new_end_discount_and_qty(
    owner, stocked
):
    o = make_offer(owner, line(stocked, qty=5))
    with pytest.raises(errors.LockedField) as exc:
        later = same_as(o, line(stocked, qty=5), starts_at=o.starts_at + timedelta(hours=1))
        offers.update_offer(o.pk, actor=owner, loaded_at=o.updated_at, data=later)
    assert exc.value.fields == ("starts_at",)
    with pytest.raises(errors.LockedField):
        offers.update_offer(o.pk, actor=owner, loaded_at=o.updated_at,
            data=same_as(o, line(stocked, qty=5), slug="other"))  # fmt: skip
    new_end = o.ends_at + timedelta(days=1)
    u = offers.update_offer(
        o.pk, actor=owner, loaded_at=o.updated_at,
        data=same_as(o, line(stocked, qty=6, value="50"), ends_at=new_end),
    )  # fmt: skip
    ln = u.lines.get()
    assert (ln.offer_qty, ln.value, ln.ends_at) == (6, D("50.00"), new_end)
    assert u.starts_at == o.starts_at


def test_an_ended_offer_is_read_only(owner, stocked):
    o = make_offer(owner, line(stocked))
    ended = offers.end_now(o.pk, actor=owner)
    with pytest.raises(errors.OfferStateError):
        offers.update_offer(
            o.pk, actor=owner, loaded_at=ended.updated_at, data=same_as(ended, line(stocked))
        )


def test_qty_cannot_go_below_reserved_plus_sold_and_a_new_end_must_be_in_the_future(owner, stocked):
    o = make_offer(owner, line(stocked, qty=5))
    place((stocked, 3))
    with pytest.raises(errors.ValidationFailed) as exc:
        offers.update_offer(
            o.pk, actor=owner, loaded_at=o.updated_at, data=same_as(o, line(stocked, qty=2))
        )
    assert f"v{stocked.pk}_qty" in exc.value.errors
    with pytest.raises(errors.ValidationFailed) as exc:
        past = same_as(o, line(stocked, qty=5), ends_at=timezone.now() - timedelta(minutes=5))
        offers.update_offer(o.pk, actor=owner, loaded_at=o.updated_at, data=past)
    assert "ends_at" in exc.value.errors
    ok = offers.update_offer(
        o.pk, actor=owner, loaded_at=o.updated_at, data=same_as(o, line(stocked, qty=3))
    )
    assert ok.lines.get().offer_qty == 3


def test_a2_raising_qty_is_limited_by_stock_only_when_it_goes_up(owner, stocked):
    o = make_offer(owner, line(stocked, qty=15))
    place((stocked, 10), ip="i1", session="s1")  # 10 left in stock; offer: 10 reserved, 5 open
    # keeping 15 (stock only 10 free) is fine: not raised
    offers.update_offer(
        o.pk,
        actor=owner,
        loaded_at=o.updated_at,
        data=same_as(o, line(stocked, qty=15, value="25")),
    )
    o.refresh_from_db()
    # raising to 20: open qty 10 > 10 free? 20 - 10 used = 10 <= 10 free: allowed; to 21 is not
    offers.update_offer(
        o.pk,
        actor=owner,
        loaded_at=o.updated_at,
        data=same_as(o, line(stocked, qty=20, value="25")),
    )
    o.refresh_from_db()
    with pytest.raises(errors.ValidationFailed):
        offers.update_offer(
            o.pk,
            actor=owner,
            loaded_at=o.updated_at,
            data=same_as(o, line(stocked, qty=21, value="25")),
        )


def test_a_line_with_orders_cannot_be_removed_but_an_unused_one_can(owner, stocked, variant2):
    stock_up(owner, variant2, 10)
    o = make_offer(owner, line(stocked, qty=5), line(variant2, qty=5))
    place((stocked, 1))
    with pytest.raises(errors.ValidationFailed) as exc:
        offers.update_offer(
            o.pk, actor=owner, loaded_at=o.updated_at, data=same_as(o, line(variant2, qty=5))
        )
    assert f"v{stocked.pk}_on" in exc.value.errors
    u = offers.update_offer(
        o.pk, actor=owner, loaded_at=o.updated_at, data=same_as(o, line(stocked, qty=5))
    )
    assert [ln.variant_id for ln in u.lines.all()] == [stocked.pk]


def test_a_line_added_to_a_running_offer_starts_now_and_keeps_the_others_ids(
    owner, stocked, variant2
):
    stock_up(owner, variant2, 10)
    o = make_offer(owner, line(stocked, qty=5))
    first_id = o.lines.get().pk
    u = offers.update_offer(o.pk, actor=owner, loaded_at=o.updated_at,
        data=same_as(o, line(stocked, qty=5), line(variant2, qty=3)))  # fmt: skip
    rows = {ln.variant_id: ln for ln in u.lines.all()}
    assert rows[stocked.pk].pk == first_id  # updated in place, never deleted and recreated
    assert rows[variant2.pk].starts_at > o.starts_at  # A13
    assert rows[variant2.pk].ends_at == u.ends_at


def test_update_overlap_with_another_offer_is_422(owner, stocked, variant2):
    stock_up(owner, variant2, 10)
    other = offers.create_offer(actor=owner, data=base(line(variant2), title_en="Other"))
    o = offers.create_offer(actor=owner, data=base(line(stocked), title_en="Mine"))
    with pytest.raises(errors.ValidationFailed) as exc:
        offers.update_offer(
            o.pk,
            actor=owner,
            loaded_at=o.updated_at,
            data=same_as(o, line(stocked), line(variant2)),
        )
    assert f"v{variant2.pk}_on" in exc.value.errors
    assert other.lines.count() == 1 and o.lines.count() == 1


# --- end now / delete / duplicate -------------------------------------------------------------
def test_end_now_moves_the_offer_and_line_windows_and_stamps(owner, stocked):
    o = make_offer(owner, line(stocked))
    stamp = o.lines.get().updated_at
    ended = offers.end_now(o.pk, actor=owner)
    ln = ended.lines.get()
    assert ended.ends_at <= timezone.now() and ln.ends_at == ended.ends_at
    assert ln.updated_at > stamp
    assert ActivityLog.objects.filter(action="marketing.offer.ended").count() == 1
    with pytest.raises(errors.OfferStateError):  # already ended
        offers.end_now(o.pk, actor=owner)


def test_end_now_before_the_start_is_refused(owner, stocked):
    o = offers.create_offer(actor=owner, data=base(line(stocked)))
    with pytest.raises(errors.OfferStateError):
        offers.end_now(o.pk, actor=owner)


def test_delete_only_a_scheduled_offer_without_uses(owner, stocked):
    o = offers.create_offer(actor=owner, data=base(line(stocked)))
    offers.delete_offer(o.pk, actor=owner)
    assert not Offer.objects.exists() and not OfferLine.objects.exists()
    log = ActivityLog.objects.get(action="marketing.offer.deleted")
    assert log.data["slug"] == "christmas"
    running = make_offer(owner, line(stocked))
    with pytest.raises(errors.OfferStateError):
        offers.delete_offer(running.pk, actor=owner)
    with pytest.raises(errors.OfferNotFound):
        offers.delete_offer(999999, actor=owner)


def test_delete_refuses_a_scheduled_offer_that_has_uses(owner, stocked):
    o = offers.create_offer(actor=owner, data=base(line(stocked)))
    # a use on a not-started offer cannot come from the shop; make one the way a bug would
    ol = o.lines.get()
    order = place((stocked, 1)).order
    OfferUse.objects.create(offer_line=ol, order_line=order.lines.get(), qty=1)
    with pytest.raises(errors.OfferStateError):
        offers.delete_offer(o.pk, actor=owner)


def test_duplicate_copies_texts_and_lines_with_empty_dates(owner, stocked):
    o = make_offer(
        owner, line(stocked, qty=4, type="fixed", value="12"), max_qty_per_order=2, priority=5
    )
    dup = offers.duplicate_input(o.pk)
    assert dup.starts_at is None and dup.ends_at is None and dup.slug == ""
    assert (dup.title_it, dup.max_qty_per_order, dup.priority) == ("Natale", 2, 5)
    assert dup.lines == (LineInput(stocked.pk, "fixed", D("12.00"), 4),)
    with pytest.raises(errors.OfferNotFound):
        offers.duplicate_input(999999)
    assert replace(dup, ends_at=timezone.now() + timedelta(days=1)).title_it == "Natale"


# --- banners (OF30, A16) ----------------------------------------------------------------------
def test_banner_upload_is_re_encoded_stored_under_offers_and_replaced_cleanly(
    owner, stocked, settings, tmp_path
):
    settings.MEDIA_ROOT = tmp_path
    settings.STORAGES = {**settings.STORAGES, "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": str(tmp_path), "base_url": "/media/"},
    }}  # fmt: skip
    o = offers.create_offer(actor=owner, data=base(line(stocked), banner_desktop=png()))
    first = o.banner_desktop.name
    assert re.fullmatch(r"offers/banner-[0-9a-f]{32}\.webp", first)  # not guessable
    assert (tmp_path / first).exists() and not o.banner_mobile
    with Image.open(tmp_path / first) as img:
        assert img.format == "WEBP"
    with pytest.raises(errors.ValidationFailed) as exc:
        offers.create_offer(
            actor=owner,
            data=base(line(stocked), title_en="Bad", banner_mobile=io.BytesIO(b"GIF8 nope")),
        )
    assert "banner_mobile" in exc.value.errors


def test_a_rolled_back_create_leaves_no_file_behind(owner, stocked, settings, tmp_path):
    settings.STORAGES = {**settings.STORAGES, "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": str(tmp_path), "base_url": "/media/"},
    }}  # fmt: skip
    with pytest.raises(errors.ValidationFailed):
        offers.create_offer(actor=owner, data=base(line(stocked, qty=999), banner_desktop=png()))
    assert not list(tmp_path.rglob("*.webp"))


def test_update_replaces_and_removes_banners_deleting_old_files_on_commit(
    owner, stocked, settings, tmp_path, django_capture_on_commit_callbacks
):
    settings.STORAGES = {**settings.STORAGES, "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": str(tmp_path), "base_url": "/media/"},
    }}  # fmt: skip
    o = offers.create_offer(actor=owner, data=base(line(stocked), banner_desktop=png()))
    old = o.banner_desktop.name
    with django_capture_on_commit_callbacks(execute=True):
        u = offers.update_offer(o.pk, actor=owner, loaded_at=o.updated_at,
            data=same_as(o, line(stocked), banner_desktop=png()))  # fmt: skip
    assert u.banner_desktop.name != old and not (tmp_path / old).exists()
    assert (tmp_path / u.banner_desktop.name).exists()
    current = u.banner_desktop.name
    with django_capture_on_commit_callbacks(execute=True):
        r = offers.update_offer(o.pk, actor=owner, loaded_at=u.updated_at,
            data=same_as(u, line(stocked), remove_banner_desktop=True))  # fmt: skip
    assert not r.banner_desktop and not (tmp_path / current).exists()


# --- fix round 1 ------------------------------------------------------------------------------
def test_a_running_offer_stays_editable_after_a_used_variant_is_deactivated(owner, stocked):
    from apps.catalogue.models import Variant

    o = make_offer(owner, line(stocked, qty=5))
    OfferLine.objects.filter(offer=o).update(reserved_qty=1)
    Variant.objects.filter(pk=stocked.pk).update(active=False)
    later = o.ends_at + timedelta(days=1)
    u = offers.update_offer(
        o.pk,
        actor=owner,
        loaded_at=o.updated_at,
        data=same_as(o, line(stocked, qty=5), ends_at=later),
    )
    assert u.ends_at == later and u.lines.get().ends_at == later


def test_a_price_drop_under_a_fixed_line_does_not_block_a_title_edit(owner, stocked):
    from apps.catalogue.models import Variant

    o = make_offer(owner, line(stocked, qty=5, type="fixed", value="20"))
    Variant.objects.filter(pk=stocked.pk).update(price=D("15.00"))  # the offer price is now above
    ln = line(stocked, qty=5, type="fixed", value="20")
    u = offers.update_offer(
        o.pk, actor=owner, loaded_at=o.updated_at, data=same_as(o, ln, title_en="Winter")
    )
    assert u.title_en == "Winter"
    changed = line(stocked, qty=5, type="fixed", value="21")  # a CHANGED value is still checked
    with pytest.raises(errors.ValidationFailed) as exc:
        offers.update_offer(o.pk, actor=owner, loaded_at=u.updated_at, data=same_as(u, changed))
    assert f"p{stocked.product_id}_value" in exc.value.errors


def test_a_changed_value_on_an_inactive_variant_is_refused(owner, stocked):
    from apps.catalogue.models import Variant

    o = make_offer(owner, line(stocked, qty=5))
    Variant.objects.filter(pk=stocked.pk).update(active=False)
    with pytest.raises(errors.ValidationFailed) as exc:
        offers.update_offer(
            o.pk, actor=owner, loaded_at=o.updated_at,
            data=same_as(o, line(stocked, qty=5, value="30")),
        )  # fmt: skip
    assert f"v{stocked.pk}_on" in exc.value.errors


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "-Infinity", "sNaN"])
def test_a_non_finite_discount_value_is_a_field_error_not_a_500(owner, stocked, bad):
    with pytest.raises(errors.ValidationFailed) as exc:
        offers.create_offer(actor=owner, data=base(LineInput(stocked.pk, "pct", Decimal(bad), 5)))
    assert f"p{stocked.product_id}_value" in exc.value.errors
