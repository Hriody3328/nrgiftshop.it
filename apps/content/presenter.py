"""One path from a banner (live, unsaved preview or built-in default) to what the storefront
partials read (plan-009). The partials use `BannerView` only."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.templatetags.static import static
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext as _

from . import banner_rules
from .banner_models import Banner, Focus, LinkKind, Position, Slot, Tone


@dataclass(frozen=True)
class Cta:
    text: str
    href: str


@dataclass(frozen=True)
class Picture:
    src: str
    width: int
    height: int
    phone_src: str = ""  # "" = no phone <source>
    phone_width: int = 0
    phone_height: int = 0
    phone_uploaded: bool = False  # an own phone image (class bn-fm)


@dataclass(frozen=True)
class BannerView:
    slot: str
    position: str
    tone: str
    focus: str
    classes: str  # "bn-tone-… bn-pos-… bn-f-…" + " bn-fm" with an own phone image
    eyebrow: str
    headline: str
    accent: str
    text: str
    cta: Cta | None
    cta2: Cta | None
    picture: Picture
    is_default: bool


@dataclass(frozen=True)
class HomeBanners:
    hero: BannerView
    promo_a: BannerView
    promo_b: BannerView


def _lang(lang: str) -> str:
    return "en" if (lang or "").lower().startswith("en") else "it"


def href_for(kind: str, ref: str, lang: str, known_categories: Collection[str]) -> str:
    """The link in this language. A bad path or a category that is not public -> the shop."""
    with translation.override(_lang(lang)):
        shop = reverse("storefront:shop")
        if kind == LinkKind.NEW:
            return f"{shop}?new=1"
        if kind == LinkKind.OFFERS:
            return f"{shop}?offer=all"
        if kind == LinkKind.CATEGORY:
            return f"{shop}?{urlencode({'cat': ref})}" if ref in known_categories else shop
        if kind in (LinkKind.OCCASION, LinkKind.RECIPIENT) and ref:
            param = "occ" if kind == LinkKind.OCCASION else "per"
            return f"{shop}?{urlencode({param: ref})}"
        if kind == LinkKind.ABOUT:
            return reverse("storefront:about")
        if kind == LinkKind.CONTACT:
            return reverse("storefront:contact")
        if kind == LinkKind.PATH:
            host = urlsplit(settings.SITE_URL).netloc
            try:
                return banner_rules.clean_link(kind, ref, site_host=host)
            except ValueError:
                return shop
        return shop


def _classes(position: str, tone: str, focus: str, phone_uploaded: bool) -> str:
    classes = f"bn-tone-{tone} bn-pos-{position} bn-f-{focus}"
    return f"{classes} bn-fm" if phone_uploaded else classes


def _default_picture(slot: str) -> Picture:
    """Today's static images."""
    if slot == Slot.HERO:
        return Picture(
            src=static("storefront/img/hero.webp"),
            width=1600,
            height=900,
            phone_src=static("storefront/img/hero-sm.webp"),
            phone_width=800,
            phone_height=1000,
        )
    name = "promo-boxes" if slot == Slot.PROMO_A else "promo-new"
    return Picture(src=static(f"storefront/img/{name}.webp"), width=1000, height=640)


def _scaled(w: int | None, h: int | None, max_side: int) -> tuple[int, int]:
    """The stored size of a source image of w x h (long side <= max_side)."""
    if not w or not h:
        return 0, 0
    ratio = min(1.0, max_side / max(w, h))
    return max(1, round(w * ratio)), max(1, round(h * ratio))


def _picture(b: Banner) -> Picture:
    if not b.image:
        return _default_picture(b.slot)
    spec = banner_rules.IMAGE_SPECS[b.slot]
    width, height = _scaled(b.image_w, b.image_h, spec[banner_rules.MAIN].max_side)
    phone_src, phone_size, uploaded = "", (0, 0), False
    if b.image_mobile:
        phone_src, uploaded = b.image_mobile.url, True
        phone_size = _scaled(b.mobile_w, b.mobile_h, spec[banner_rules.PHONE].max_side)
    elif b.image_small:
        phone_src = b.image_small.url
        phone_size = _scaled(b.image_w, b.image_h, spec[banner_rules.MAIN].small_side or 0)
    return Picture(
        src=b.image.url,
        width=width,
        height=height,
        phone_src=phone_src,
        phone_width=phone_size[0],
        phone_height=phone_size[1],
        phone_uploaded=uploaded,
    )


def view_of(banner: Banner, lang: str, known_categories: Collection[str]) -> BannerView:
    """A saved banner or an unsaved `Banner(...)` of the preview. EN falls back to IT per field;
    a button without a text is left out; without an image the slot's static one stands in."""
    code = _lang(lang)

    def tr(field: str) -> str:
        if code != "it" and (text := getattr(banner, f"{field}_{code}", "")):
            return str(text)
        return str(getattr(banner, f"{field}_it", "") or "")

    def cta(prefix: str) -> Cta | None:
        text = tr(f"{prefix}_text")
        if not text:
            return None
        kind, ref = getattr(banner, f"{prefix}_kind"), getattr(banner, f"{prefix}_ref")
        return Cta(text, href_for(kind, ref, code, known_categories))

    hero = banner.slot == Slot.HERO
    picture = _picture(banner)
    return BannerView(
        slot=banner.slot,
        position=banner.position,
        tone=banner.tone,
        focus=banner.focus,
        classes=_classes(banner.position, banner.tone, banner.focus, picture.phone_uploaded),
        eyebrow=tr("eyebrow") if hero else "",
        headline=tr("headline"),
        accent=tr("accent") if hero else "",
        text=tr("text"),
        cta=cta("cta"),
        cta2=cta("cta2") if hero and banner.cta2_kind else None,
        picture=picture,
        is_default=False,
    )


def default_view(slot: str, lang: str, gift_box_slug: str = "") -> BannerView:
    """The built-in content: today's texts (same msgids), links and images."""
    code = _lang(lang)
    gift = (
        href_for(LinkKind.CATEGORY, gift_box_slug, code, {gift_box_slug}) if gift_box_slug else ""
    )
    shop = href_for(LinkKind.SHOP, "", code, ())
    eyebrow = accent = ""
    cta2 = None
    with translation.override(code):
        if slot == Slot.HERO:
            eyebrow = _("Welcome to Florence")
            headline = _("The right gift,")
            accent = _("chosen in Florence.")
            text = _(
                "Flowers, sweets, leather and small treasures. You choose, we take care of the "
                "wrapping."
            )
            cta = Cta(_("Discover the shop"), shop)
            cta2 = Cta(_("Gift boxes"), gift) if gift else None
        elif slot == Slot.PROMO_A:
            headline = _("Ready-made gift boxes")
            text = _("Put together by us, wrapped and ready to give.")
            cta = Cta(_("Choose a box"), gift or shop)
        else:
            headline = _("Just in")
            text = _("See what has arrived in the shop this month.")
            cta = Cta(_("See the new arrivals"), href_for(LinkKind.NEW, "", code, ()))
    return BannerView(
        slot=slot,
        position=Position.LEFT,
        tone=Tone.LIGHT,
        focus=Focus.MIDDLE_CENTER,
        classes=_classes(Position.LEFT, Tone.LIGHT, Focus.MIDDLE_CENTER, False),
        eyebrow=eyebrow,
        headline=headline,
        accent=accent,
        text=text,
        cta=cta,
        cta2=cta2,
        picture=_default_picture(slot),
        is_default=True,
    )


def home_views(
    lang: str,
    live: Mapping[str, Banner],
    gift_box_slug: str,
    known_categories: Collection[str],
) -> HomeBanners:
    """The three slots of the home page: the live banner, else the built-in one."""

    def pick(slot: str) -> BannerView:
        banner = live.get(slot)
        if banner is None:
            return default_view(slot, lang, gift_box_slug)
        return view_of(banner, lang, known_categories)

    return HomeBanners(hero=pick(Slot.HERO), promo_a=pick(Slot.PROMO_A), promo_b=pick(Slot.PROMO_B))


def preview_views(
    banner: Banner,
    lang: str,
    live: Mapping[str, Banner],
    gift_box_slug: str,
    known_categories: Collection[str],
) -> HomeBanners:
    """`home_views` as it would be with the edited `banner` in its slot."""
    return home_views(lang, {**live, banner.slot: banner}, gift_box_slug, known_categories)
