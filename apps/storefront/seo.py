"""What search engines and link previews read on a public page (plan-015, owner 2026-12-31).

Pure presentation: canonical addresses, the schema.org blocks (JSON-LD) and the preview image.
No queries here; the sitemap's reads are in `selectors/sitemap.py`. Every address is built on
`SITE_URL`, never on the Host header, so the bare server IP or `www` never becomes the address
that a search engine keeps.
"""

import json
from typing import Any

from django.conf import settings
from django.http import HttpRequest
from django.templatetags.static import static
from django.urls import reverse
from django.utils.safestring import SafeString, mark_safe
from django.utils.translation import gettext

from apps.shop.models import ShopSettings

from .selectors.product import ProductPage

SCHEMA = "https://schema.org"
CURRENCY = "EUR"
SHARE_IMAGE = "storefront/img/logo.jpg"

# As in `json_script`: nothing in the data can close the <script> element.
_JSON_ESCAPES = {ord(">"): "\\u003E", ord("<"): "\\u003C", ord("&"): "\\u0026"}


def absolute(path: str) -> str:
    """`path` on the shop's own address; an address that is already absolute stays as it is."""
    if path.startswith(("https://", "http://")):
        return path
    return f"{settings.SITE_URL.rstrip('/')}/{path.lstrip('/')}"


def canonical_url(request: HttpRequest) -> str:
    """The page without its query string: filters, sort orders, `?v=` and `?coupon=` are the same
    page. The one exception is the shop filtered on a single category or occasion, which the
    menus and the sitemap link as a page of its own."""
    match = request.resolver_match
    if match is not None and match.view_name == "storefront:shop":
        for key in ("cat", "occ"):
            if list(request.GET) == [key] and _is_slug(request.GET.getlist(key)):
                return absolute(f"{request.path}?{key}={request.GET[key]}")
    return absolute(request.path)


def _is_slug(values: list[str]) -> bool:
    return (
        len(values) == 1
        and 0 < len(values[0]) <= 80
        and values[0].isascii()
        and values[0].replace("-", "").replace("_", "").isalnum()
    )


def share_image(path: str = "") -> str:
    """The picture of a link preview; the shop's logo when the page has none."""
    return absolute(path or static(SHARE_IMAGE))


def json_ld(data: dict[str, Any]) -> SafeString:
    """The text of a `<script type="application/ld+json">`: a data block, never executed, so the
    CSP (`script-src 'self'`) leaves it alone."""
    raw = json.dumps({"@context": SCHEMA, **data}, ensure_ascii=False)
    return mark_safe(raw.translate(_JSON_ESCAPES))  # noqa: S308 (escaped just above)


def _availability(*, sold_out: bool) -> str:
    if sold_out:
        return f"{SCHEMA}/OutOfStock"
    # Until the online checkout opens, the shop in Florence is the only place to buy.
    online = bool(settings.STOREFRONT_CART_ENABLED and settings.ORDERS_CHECKOUT_OPEN)
    return f"{SCHEMA}/{'InStock' if online else 'InStoreOnly'}"


def product_ld(page: ProductPage, shop: ShopSettings) -> dict[str, Any]:
    url = absolute(reverse("storefront:product", kwargs={"slug": page.slug}))
    offer: dict[str, Any] = {
        "url": url,
        "priceCurrency": CURRENCY,
        "availability": _availability(sold_out=page.sold_out),
        "seller": {"@type": "Organization", "name": shop.shop_name},
    }
    if page.price_low == page.price_high:
        offer |= {"@type": "Offer", "price": f"{page.price_low:.2f}"}
    else:
        offer |= {
            "@type": "AggregateOffer",
            "lowPrice": f"{page.price_low:.2f}",
            "highPrice": f"{page.price_high:.2f}",
            "offerCount": len(page.variants),
        }
    data: dict[str, Any] = {
        "@type": "Product",
        "name": page.name,
        "url": url,
        "category": page.category,
        "offers": offer,
    }
    text = page.description or page.short
    if text:
        data["description"] = text
    if page.images:
        data["image"] = [absolute(image.image_url) for image in page.images]
    return data


def breadcrumb_ld(page: ProductPage) -> dict[str, Any]:
    shop_path = reverse("storefront:shop")
    steps = (
        (gettext("Home"), reverse("storefront:home")),
        (page.category, f"{shop_path}?cat={page.category_slug}"),
        (page.name, reverse("storefront:product", kwargs={"slug": page.slug})),
    )
    return {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i, "name": name, "item": absolute(path)}
            for i, (name, path) in enumerate(steps, start=1)
        ],
    }


def shop_ld(shop: ShopSettings) -> dict[str, Any]:
    """The shop itself, on the home page. Only what the owner has filled in is told."""
    data: dict[str, Any] = {
        "@type": "Store",
        "name": shop.shop_name,
        "url": absolute(reverse("storefront:home")),
        "image": share_image(),
    }
    if shop.address_street and shop.address_city:
        address = {
            "@type": "PostalAddress",
            "streetAddress": shop.address_street,
            "postalCode": shop.address_cap,
            "addressLocality": shop.address_city,
            "addressRegion": shop.address_province,
            "addressCountry": "IT",
        }
        data["address"] = {key: value for key, value in address.items() if value}
    optional = {
        "telephone": shop.phone,
        "email": shop.email,
        "vatID": shop.vat_number,
        "sameAs": [link for link in (shop.instagram_url, shop.facebook_url) if link],
    }
    return data | {key: value for key, value in optional.items() if value}
