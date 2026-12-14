from django.urls import URLPattern, URLResolver, path
from django.utils.translation import gettext_lazy as _

from .views import contact, home, pages, product, shop, wishlist

app_name = "storefront"

# Paths are translated: the IT strings live in locale/it/LC_MESSAGES/django.po (EN = the msgid).
urlpatterns: list[URLPattern | URLResolver] = [
    path("", home.home, name="home"),
    path(_("new-arrivals/"), home.home_new, name="home_new"),
    path(_("shop/"), shop.shop, name="shop"),
    path(_("search/suggest/"), shop.search_suggest, name="search_suggest"),
    path(_("product/<slug:slug>/"), product.product, name="product"),
    path(_("about/"), pages.about, name="about"),
    path(_("contact/"), contact.contact, name="contact"),
    path(_("wishlist/"), wishlist.wishlist, name="wishlist"),
    path(_("wishlist/cards/"), wishlist.wishlist_cards, name="wishlist_cards"),
    path(_("privacy/"), pages.privacy, name="privacy"),
]
