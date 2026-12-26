from datetime import timedelta

import pytest
from django.utils import timezone

from apps.content import banner_rules as rules
from apps.content.banner_models import Banner

NOW = timezone.now()
HOUR = timedelta(hours=1)
HOST = "shop.example.test"


def _b(pk=1, slot="hero", starts=-HOUR, ends=None, status="published"):
    return Banner(
        pk=pk,
        slot=slot,
        status=status,
        starts_at=None if starts is None else NOW + starts,
        ends_at=None if ends is None else NOW + ends,
    )


@pytest.mark.parametrize(
    ("banner", "live_ids", "expected"),
    [
        (_b(status="draft", ends=-HOUR), {1}, "draft"),
        (_b(starts=HOUR), set(), "scheduled"),
        (_b(starts=timedelta()), {1}, "live"),
        (_b(starts=timedelta()), set(), "waiting"),
        (_b(ends=timedelta()), {1}, "ended"),
        (_b(ends=HOUR), {1}, "live"),
    ],
)
def test_display_status(banner, live_ids, expected):
    assert rules.display_status(banner, NOW, live_ids) == expected


def test_window_edges():
    assert rules.in_window(_b(starts=timedelta()), NOW)
    assert not rules.in_window(_b(ends=timedelta()), NOW)
    assert not rules.in_window(_b(starts=HOUR), NOW)
    assert not rules.in_window(_b(status="draft"), NOW)


def test_pick_live_latest_start_then_higher_id_then_fallback():
    old = _b(pk=1, starts=-3 * HOUR)
    new = _b(pk=2, starts=-HOUR, ends=HOUR)
    tie = _b(pk=3, starts=-HOUR, ends=HOUR)
    promo = _b(pk=4, slot="promo_a")
    assert rules.pick_live([tie, old, new, promo], NOW) == {"hero": tie, "promo_a": promo}
    assert rules.pick_live([old, new], NOW) == {"hero": new}
    assert rules.pick_live([old, new], NOW + 2 * HOUR) == {"hero": old}
    assert rules.pick_live([], NOW) == {}


@pytest.mark.parametrize("kind", ["shop", "new", "offers", "about", "contact"])
def test_kinds_without_a_target_drop_the_ref(kind):
    assert rules.clean_link(kind, "junk", site_host=HOST) == ""


@pytest.mark.parametrize("kind", ["category", "occasion", "recipient"])
def test_term_kinds_take_a_slug(kind):
    assert rules.clean_link(kind, "Box-Regalo", site_host=HOST) == "box-regalo"
    for bad in ("", "a b", "a&b=1", "x" * 81):
        with pytest.raises(ValueError):
            rules.clean_link(kind, bad, site_host=HOST)


@pytest.mark.parametrize(
    ("ref", "expected"),
    [
        ("/it/x", "/it/x"),
        ("/en/shop/?cat=a&occ=b", "/en/shop/?cat=a&occ=b"),
        (f"https://{HOST}/en/x", "/en/x"),
        (f"http://{HOST.upper()}/it/x?q=1#top", "/it/x?q=1#top"),
        ("/it/" + "a" * 196, "/it/" + "a" * 196),
    ],
)
def test_good_paths(ref, expected):
    assert rules.clean_link("path", ref, site_host=HOST) == expected


@pytest.mark.parametrize(
    "ref",
    [
        "",
        "//evil.com/it/",
        "https://evil.com",
        "https://evil.com/it/x",
        f"https://{HOST}.evil.com/it/x",
        f"https://user@{HOST}/it/x",
        f"https://{HOST}//evil.com",
        "javascript:alert(1)",
        "/\\x",
        "/it/\\evil",
        "/portal/",
        "/it",
        "/fr/x",
        "it/x",
        "/it/a b",
        "/it/a\tb",
        "/it/a\x00",
        "/it//x",
        "/it/../portal/",
        "/it/%2e%2e/portal/",
        "https://[bad/it/",
        "/it/" + "a" * 197,
    ],
)
def test_bad_paths(ref):
    with pytest.raises(ValueError):
        rules.clean_link("path", ref, site_host=HOST)


def test_unknown_kind_is_refused():
    with pytest.raises(ValueError):
        rules.clean_link("blog", "", site_host=HOST)


@pytest.mark.parametrize(
    ("slot", "which", "size", "errors", "warnings"),
    [
        ("hero", "main", (1920, 800), 0, 0),
        ("hero", "main", (1199, 800), 1, 0),
        ("hero", "main", (1200, 399), 1, 0),
        ("hero", "main", (1200, 400), 0, 1),  # soft
        ("hero", "main", (2000, 2000), 0, 1),  # shape
        ("hero", "phone", (1080, 1350), 0, 0),
        ("hero", "phone", (599, 900), 1, 0),
        ("promo_a", "main", (1200, 760), 0, 0),
        ("promo_b", "main", (799, 600), 1, 0),
        ("promo_b", "phone", (900, 700), 0, 0),
        ("promo_b", "phone", (600, 400), 0, 1),
    ],
)
def test_image_problems(slot, which, size, errors, warnings):
    got_errors, got_warnings = rules.image_problems(slot, which, *size)
    assert (len(got_errors), len(got_warnings)) == (errors, warnings)


BRIGHT, DARK = 230, 30
LEFT_BRIGHT = [BRIGHT, DARK, DARK] * 3
TOP_BRIGHT = [BRIGHT] * 3 + [DARK] * 6


def _read(slot="hero", position="left", tone="light", luma=None, mobile=None):
    out = rules.readability(slot=slot, position=position, tone=tone, luma=luma, mobile_luma=mobile)
    return ["desktop" if "desktop" in m else "phones" for m in out]


@pytest.fixture
def thin_veil(monkeypatch):
    """No veil: the bare photo is judged (the rule's plumbing, independent of the CSS veils)."""
    monkeypatch.setattr(
        rules, "VEILS", {key: (0.0, luma) for key, (_a, luma) in rules.VEILS.items()}
    )


@pytest.mark.parametrize("slot", ["hero", "promo_a"])
@pytest.mark.parametrize("position", ["left", "center", "right"])
def test_todays_veils_keep_any_photo_readable(slot, position):
    # the veils in banners.css are strong enough that no photo hides the text
    assert _read(slot=slot, position=position, luma=[255] * 9) == []
    assert _read(slot=slot, position=position, tone="dark", luma=[0] * 9) == []


def test_the_veil_is_blended_in(monkeypatch):
    monkeypatch.setattr(rules, "VEILS", {("hero", "light", "desktop"): (0.5, 0)})
    # desktop: 0.5 * 0 + 0.5 * 255 = 127.5, readable; phones: no veil listed, the bare photo
    assert _read(luma=[255] * 9) == ["phones"]


@pytest.mark.usefixtures("thin_veil")
def test_readability_table():
    assert _read(luma=LEFT_BRIGHT) == ["desktop"]
    assert _read(position="right", luma=LEFT_BRIGHT) == []
    assert _read(position="center", luma=LEFT_BRIGHT) == []
    assert _read(tone="dark", position="right", luma=LEFT_BRIGHT) == ["desktop"]
    assert _read(luma=[BRIGHT] * 9) == ["desktop", "phones"]
    assert _read(tone="dark", luma=[BRIGHT] * 9) == []
    # a promo's text sits low: the top row does not count
    assert _read(slot="promo_a", position="center", luma=TOP_BRIGHT) == []
    assert _read(slot="hero", position="center", luma=[*[255] * 3, *[140] * 6]) == [
        "desktop",
        "phones",
    ]
    # thresholds are strict
    assert _read(luma=[170] * 9) == [] and _read(tone="dark", luma=[90] * 9) == []


@pytest.mark.usefixtures("thin_veil")
def test_readability_phone_image_and_unknown_grids():
    assert _read(luma=[DARK] * 9, mobile=[BRIGHT] * 9) == ["phones"]
    assert _read(luma=[BRIGHT] * 9, mobile=[]) == ["desktop"]  # [] = unsaved phone image
    assert _read(luma=None) == [] and _read(luma=[]) == []
