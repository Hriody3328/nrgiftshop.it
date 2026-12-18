from django.urls import URLPattern, URLResolver, path
from django.utils.translation import gettext_lazy as _

from .views import (
    account,
    account_auth,
    account_orders,
    account_privacy,
    account_settings,
    cart,
    checkout,
    contact,
    coupon,
    home,
    pages,
    pay,
    product,
    shop,
    tracking,
    wishlist,
)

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
    path(_("wishlist/sync/"), wishlist.wishlist_sync, name="wishlist_sync"),
    path(_("wishlist/items/"), wishlist.wishlist_items, name="wishlist_items"),
    path(_("privacy/"), pages.privacy, name="privacy"),
    path(_("terms-of-sale/"), pages.terms, name="terms"),
    path(_("cart/"), cart.cart, name="cart"),
    path(_("cart/items/"), cart.cart_add, name="cart_add"),
    path(_("cart/items/<int:variant_id>/"), cart.cart_update, name="cart_update"),
    path(_("cart/items/<int:variant_id>/remove/"), cart.cart_remove, name="cart_remove"),
    path(_("cart/coupon/"), coupon.cart_coupon, name="cart_coupon"),
    path(_("cart/coupon/remove/"), coupon.cart_coupon_remove, name="cart_coupon_remove"),
    path(_("checkout/"), checkout.checkout, name="checkout"),
    path(_("checkout/quote/"), checkout.checkout_quote, name="checkout_quote"),
    path(_("checkout/coupon/"), coupon.checkout_coupon, name="checkout_coupon"),
    path(
        _("checkout/coupon/remove/"), coupon.checkout_coupon_remove, name="checkout_coupon_remove"
    ),
    path(_("checkout/done/<str:number>/"), checkout.checkout_done, name="checkout_done"),
    path(_("order/resend-link/"), tracking.order_link, name="order_link"),
    path(_("order/<str:number>/"), tracking.order, name="order"),
    path(_("order/<str:number>/pay/"), pay.pay, name="order_pay"),
    path(_("order/<str:number>/reorder/"), account_orders.reorder, name="order_reorder"),
    path(
        _("order/<str:number>/cancel-request/"),
        account_orders.cancel_request,
        name="order_cancel_request",
    ),
    path(_("order/<str:number>/receipt/"), account_orders.receipt, name="order_receipt"),
    # customer accounts (plan-007)
    path(_("login/"), account_auth.login, name="login"),
    path(_("account/"), account.home, name="account"),
    path(_("account/profile/"), account.profile, name="account_profile"),
    path(_("account/addresses/"), account.addresses, name="account_addresses"),
    path(_("account/addresses/new/"), account.address_new, name="account_address_new"),
    path(_("account/addresses/<int:pk>/"), account.address_edit, name="account_address_edit"),
    path(
        _("account/addresses/<int:pk>/delete/"),
        account.address_delete,
        name="account_address_delete",
    ),
    path(
        _("account/addresses/<int:pk>/default/"),
        account.address_default,
        name="account_address_default",
    ),
    path(_("account/orders/"), account_orders.orders, name="account_orders"),
    path(_("account/settings/"), account_settings.settings_page, name="account_settings"),
    path(_("account/settings/language/"), account_settings.language, name="account_language"),
    path(
        _("account/settings/newsletter/"),
        account_settings.newsletter,
        name="account_newsletter",
    ),
    path(
        _("account/settings/sign-out-everywhere/"),
        account_settings.signout_all,
        name="account_signout_all",
    ),
    path(_("account/confirm/"), account_auth.confirm, name="account_confirm"),
    path(_("account/privacy/export/"), account_privacy.export, name="account_export"),
    path(_("account/privacy/delete/"), account_privacy.delete, name="account_delete"),
]
