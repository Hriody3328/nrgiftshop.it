from django.urls import URLPattern, URLResolver, path
from django.utils.translation import gettext_lazy as _

from .views import cart, checkout, contact, home, pages, pay, product, shop, tracking, wishlist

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
    path(_("terms-of-sale/"), pages.terms, name="terms"),
    path(_("cart/"), cart.cart, name="cart"),
    path(_("cart/items/"), cart.cart_add, name="cart_add"),
    path(_("cart/items/<int:variant_id>/"), cart.cart_update, name="cart_update"),
    path(_("cart/items/<int:variant_id>/remove/"), cart.cart_remove, name="cart_remove"),
    path(_("checkout/"), checkout.checkout, name="checkout"),
    path(_("checkout/quote/"), checkout.checkout_quote, name="checkout_quote"),
    path(_("checkout/done/<str:number>/"), checkout.checkout_done, name="checkout_done"),
    path(_("order/resend-link/"), tracking.order_link, name="order_link"),
    path(_("order/<str:number>/"), tracking.order, name="order"),
    path(_("order/<str:number>/pay/"), pay.pay, name="order_pay"),
]
