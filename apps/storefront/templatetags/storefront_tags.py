from typing import Any

from django import template
from django.conf import settings
from django.http import HttpRequest, QueryDict
from django.urls import translate_url
from django.utils.html import format_html
from django.utils.safestring import SafeString, mark_safe
from django.utils.translation import gettext

from apps.core.robots import is_private
from apps.marketing.offer_messages import split_note
from apps.storefront import seo

register = template.Library()

HEART_PATH = (
    "M12 20s-7-4.4-9.2-8.7C1.3 8.2 3.2 4.5 6.8 4.5c2.1 0 3.6 1.2 4.2 2.4.6-1.2 2.1-2.4 4.2-2.4"
    " 3.6 0 5.5 3.7 4 6.8C19 15.6 12 20 12 20z"
)


@register.simple_tag(takes_context=True)
def hreflang_links(context: template.Context) -> list[tuple[str, str]]:
    """(language code, absolute URL) of the current page in every site language.

    The default language (`LANGUAGE_CODE`) comes first so it can serve as `x-default`.
    A page whose URL is not a plain translation of itself (the product slug differs per language)
    puts `alternate_paths={"it": path, "en": path}` in its context; those paths win.
    The addresses are the canonical ones (`SITE_URL`, no sort or page), as search engines ask.
    """
    request: HttpRequest | None = context.get("request")
    if request is None or request.resolver_match is None:  # no alternates on error pages
        return []
    codes = sorted(
        (code for code, _ in settings.LANGUAGES), key=lambda c: c != settings.LANGUAGE_CODE
    )
    alternate_paths = context.get("alternate_paths")
    if alternate_paths:
        return [
            (code, seo.absolute(alternate_paths[code])) for code in codes if code in alternate_paths
        ]
    url = seo.canonical_url(request)
    return [(code, translate_url(url, code)) for code in codes]


class _CaptureNode(template.Node):
    def __init__(self, nodelist: template.NodeList, name: str) -> None:
        self.nodelist = nodelist
        self.name = name

    def render(self, context: template.Context) -> str:
        text = " ".join(self.nodelist.render(context).split())
        # The parts are escaped where they are written; a quote in a template's or a
        # translation's own text would still end an attribute.
        context[self.name] = mark_safe(text.replace('"', "&quot;"))  # noqa: S308
        return ""


@register.tag
def capture(parser: template.base.Parser, token: template.base.Token) -> _CaptureNode:
    """`{% capture as name %}...{% endcapture %}`: the rendered text on one line, ready for a tag
    or a quoted attribute. Lets the base use the title block for <title> and for og:title."""
    bits = token.split_contents()
    if len(bits) != 3 or bits[1] != "as":
        raise template.TemplateSyntaxError("Usage: {% capture as name %}...{% endcapture %}")
    nodelist = parser.parse(("endcapture",))
    parser.delete_first_token()
    return _CaptureNode(nodelist, bits[2])


@register.simple_tag(takes_context=True)
def seo_meta(context: template.Context) -> dict[str, str] | None:
    """Canonical address and preview picture; None on a private page (an order's address holds
    its key) and on an error page. `share_image` in the context is the page's own picture."""
    request: HttpRequest | None = context.get("request")
    if request is None or request.resolver_match is None or is_private(request.path_info):
        return None
    return {
        "url": seo.canonical_url(request),
        "image": seo.share_image(context.get("share_image") or ""),
    }


@register.simple_tag
def wish_button(product_id: int, extra_class: str = "") -> SafeString:
    """Heart toggle. wishlist.js flips `aria-pressed` and stores the id in localStorage."""
    return format_html(
        '<button type="button" class="pc-fav{}" data-wish="{}" aria-pressed="false"'
        ' aria-label="{}">'
        '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="{}"/></svg></button>',
        f" {extra_class}" if extra_class else "",
        product_id,
        gettext("Add to wishlist"),
        HEART_PATH,
    )


@register.simple_tag(takes_context=True)
def qs_with(context: template.Context, **changes: Any) -> str:
    """Query string of the current request with keys set or removed.

    `{% qs_with page=2 more=1 sort=None %}`: a value of None or "" removes the key, a list or
    tuple sets a repeated key, anything else replaces it. Returns "?..." (just "?" when empty).
    """
    request: HttpRequest | None = context.get("request")
    params = request.GET.copy() if request is not None else QueryDict(mutable=True)
    for key, value in changes.items():
        if value is None or value == "":
            params.pop(key, None)
        elif isinstance(value, list | tuple):
            params.setlist(key, [str(v) for v in value])
        else:
            params[key] = str(value)
    return f"?{params.urlencode()}"


@register.filter
def offer_note(line: Any) -> str:
    """The note under a split cart line ("Offer price applies to 2 units ..."); "" when the line
    is not split. `line` is an `orders.cart.selectors.CartLine`."""
    split = getattr(line, "offer_split", "")
    if not split:
        return ""
    part = next((p for p in getattr(line, "parts", ()) if p.on_offer), None)
    return split_note(split, part.qty) if part is not None else ""
