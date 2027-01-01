"""Words for the owner's Activity log (plan-008 F20): who, what, which object.

Only ids, codes and names the log already holds are shown; nothing is read from `data` except
the shop-settings section and what `describe_activity` already prints for the catalogue."""

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from django.urls import NoReverseMatch, reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.accounts.models import Role, User
from apps.audit.models import ActivityLog
from apps.catalogue.models import Product
from apps.content.banner_models import Banner
from apps.content.page_models import Page, PageKind, SystemKey
from apps.marketing.models import Coupon, Offer
from apps.orders.models import Order
from apps.portal.catalogue.tables import describe_activity
from apps.portal.orders import texts as order_texts
from apps.stock.models import Supplier

# Filter value -> menu label. The value is the action prefix before the dot.
AREAS = (
    ("order", gettext_lazy("Orders")),
    ("shipment", gettext_lazy("Shipments")),
    ("payments", gettext_lazy("Payments")),
    ("catalogue", gettext_lazy("Products")),
    ("stock", gettext_lazy("Stock")),
    ("shop", gettext_lazy("Shop settings")),
    ("user", gettext_lazy("Team")),
    ("customer", gettext_lazy("Customers")),
    ("marketing", gettext_lazy("Marketing")),
    ("content", gettext_lazy("Site content")),
    ("auth", gettext_lazy("Sign-in")),
)
_ID = re.compile(r"[0-9]{1,17}")
AREA_KEYS = frozenset(key for key, _label in AREAS)

ACTION_LABELS = {
    "auth.login": gettext_lazy("Signed in"),
    "auth.logout": gettext_lazy("Signed out"),
    "order.details_edited": gettext_lazy("Order details edited"),
    "order.tax_free_added": gettext_lazy("Tax Free record added"),
    "order.tax_free_state": gettext_lazy("Tax Free state changed"),
    "auth.login_failed": gettext_lazy("Failed sign-in"),
    "customer.signed_up": gettext_lazy("Customer signed up"),
    "customer.google_connected": gettext_lazy("Customer connected Google"),
    "customer.google_error": gettext_lazy("Google sign-in error"),
    "customer.login_refused": gettext_lazy("Customer sign-in refused"),
    "customer.profile_completed": gettext_lazy("Customer completed the profile"),
    "customer.language_changed": gettext_lazy("Customer changed language"),
    "customer.newsletter_changed": gettext_lazy("Customer changed the newsletter choice"),
    "customer.signed_out_everywhere": gettext_lazy("Customer signed out everywhere"),
    "customer.address_added": gettext_lazy("Customer added an address"),
    "customer.address_updated": gettext_lazy("Customer changed an address"),
    "customer.address_deleted": gettext_lazy("Customer deleted an address"),
    "customer.address_default_set": gettext_lazy("Customer set a default address"),
    "customer.orders_linked": gettext_lazy("Orders linked to the customer"),
    "customer.erased": gettext_lazy("Customer data erased"),
    "customer.verified_granted": gettext_lazy("Verified granted"),
    "customer.verified_revoked": gettext_lazy("Verified removed"),
    "customer.verified_link_skipped": gettext_lazy("Verified link skipped"),
    "user.owner_created": gettext_lazy("Owner created"),
    "user.staff_created": gettext_lazy("Staff member created"),
    "user.username_set": gettext_lazy("Username changed"),
    "user.role_changed": gettext_lazy("Role changed"),
    "user.deactivated": gettext_lazy("User deactivated"),
    "user.reactivated": gettext_lazy("User reactivated"),
    "user.profile_updated": gettext_lazy("Profile updated"),
    "user.language_changed": gettext_lazy("Language changed"),
    "user.password_reset_requested": gettext_lazy("Password reset requested"),
    "user.password_reset_failed": gettext_lazy("Password reset failed"),
    "shop.settings_changed": gettext_lazy("Shop settings changed"),
    "stock.adjusted": gettext_lazy("Stock adjusted"),
    "stock.written_off": gettext_lazy("Stock written off"),
    "stock.damaged_marked": gettext_lazy("Marked as damaged"),
    "stock.damaged_to_supplier": gettext_lazy("Damaged goods sent to the supplier"),
    "stock.purchase_created": gettext_lazy("Purchase recorded"),
    "stock.purchase_updated": gettext_lazy("Purchase changed"),
    "stock.purchase_voided": gettext_lazy("Purchase voided"),
    "stock.purchase_confirmed": gettext_lazy("Purchase confirmed"),
    "stock.purchase_payment_added": gettext_lazy("Supplier payment recorded"),
    "stock.purchase_payment_voided": gettext_lazy("Supplier payment voided"),
    "stock.supplier_payment_added": gettext_lazy("Supplier paid"),
    "stock.supplier_payment_voided": gettext_lazy("Supplier payment voided as a whole"),
    "stock.overpaid_converted": gettext_lazy("Overpaid purchase turned into supplier credit"),
    "stock.return_created": gettext_lazy("Purchase return recorded"),
    "stock.return_voided": gettext_lazy("Purchase return voided"),
    "stock.refund_added": gettext_lazy("Supplier refund recorded"),
    "stock.refund_voided": gettext_lazy("Supplier refund voided"),
    "stock.supplier_created": gettext_lazy("Supplier added"),
    "stock.supplier_updated": gettext_lazy("Supplier changed"),
    "order.return_created": gettext_lazy("Return recorded"),
    "order.return_requested": gettext_lazy("Return asked by the customer"),
    "order.return_approved": gettext_lazy("Return approved"),
    "order.return_rejected": gettext_lazy("Return rejected"),
    "order.return_received": gettext_lazy("Return received and checked"),
    "order.return_refund_started": gettext_lazy("Return refund started"),
    "order.return_refunded": gettext_lazy("Return refunded"),
    "order.return_closed": gettext_lazy("Return closed without refund"),
    "order.return_refund_late": gettext_lazy("Return refund arrived late"),
    "order.return_part_dropped": gettext_lazy("Return refund part dropped"),
    "order.return_refund_amount_differs": gettext_lazy("Return refund has another amount"),
    "payments.refund_started": gettext_lazy("Refund started"),
    "marketing.coupon.created": gettext_lazy("Coupon created"),
    "marketing.coupon.updated": gettext_lazy("Coupon changed"),
    "marketing.coupon.paused": gettext_lazy("Coupon paused"),
    "marketing.coupon.resumed": gettext_lazy("Coupon resumed"),
    "marketing.coupon.ended": gettext_lazy("Coupon ended"),
    "marketing.coupon.personal_created": gettext_lazy("Personal coupon created"),
    "marketing.coupon.sorry_sent": gettext_lazy("Sorry coupon sent"),
    "marketing.offer.created": gettext_lazy("Offer created"),
    "marketing.offer.updated": gettext_lazy("Offer changed"),
    "marketing.offer.ended": gettext_lazy("Offer ended"),
    "marketing.offer.deleted": gettext_lazy("Offer deleted"),
    "content.banner.created": gettext_lazy("Banner created"),
    "content.banner.updated": gettext_lazy("Banner changed"),
    "content.banner.published": gettext_lazy("Banner published"),
    "content.banner.ended": gettext_lazy("Banner ended"),
    "content.banner.unpublished": gettext_lazy("Banner unpublished"),
    "content.banner.duplicated": gettext_lazy("Banner duplicated"),
    "content.banner.deleted": gettext_lazy("Banner deleted"),
    "content.page.created": gettext_lazy("Page created"),
    "content.page.updated": gettext_lazy("Page draft saved"),
    "content.page.starter_loaded": gettext_lazy("Page suggested text loaded"),
    "content.page.published": gettext_lazy("Page published"),
    "content.page.withdrawn": gettext_lazy("Page version withdrawn"),
    "content.page.restored": gettext_lazy("Page version copied to the draft"),
    "content.page.deleted": gettext_lazy("Page deleted"),
    "content.page.image_uploaded": gettext_lazy("Page image uploaded"),
}


def action_label(entry: ActivityLog) -> str:
    action = entry.action
    if action.startswith("catalogue."):
        text = describe_activity(entry)
        return action.rsplit(".", 1)[-1].replace("_", " ").capitalize() if text == action else text
    if action in ACTION_LABELS:
        return str(ACTION_LABELS[action])
    if action.startswith(("order.", "shipment.")):
        return order_texts.activity_label(action)
    return action.rsplit(".", 1)[-1].replace("_", " ").capitalize()


def actor_label(entry: ActivityLog) -> str:
    """Staff and owner by name (email when there is no name); a customer only by number."""
    actor = entry.actor
    if actor is None:
        return _("System")
    if actor.role == Role.CUSTOMER:
        return _("Customer #%(id)s") % {"id": actor.pk}
    return actor.full_name or actor.email


@dataclass(frozen=True)
class ObjectRef:
    label: str
    url: str = ""


def _url(name: str, **kwargs: object) -> str:
    try:
        return reverse(f"portal:{name}", kwargs=kwargs)
    except NoReverseMatch:
        return ""


def _int_ids(ids: Iterable[str]) -> list[int]:
    return [int(i) for i in ids if _ID.fullmatch(i)]


def object_refs(rows: Iterable[ActivityLog], people: dict[int, User]) -> dict[int, ObjectRef]:
    """Label and link per row id. One query per object type that needs a name (orders, products,
    suppliers); team members come from `people` (already loaded for the filter)."""
    rows = list(rows)
    ids: dict[str, set[str]] = defaultdict(set)
    for r in rows:
        if r.object_type and r.object_id:
            ids[r.object_type].add(r.object_id)
    orders = {
        o.pk: o.number
        for o in Order.objects.filter(pk__in=_int_ids(ids["orders.order"])).only("number")
    }
    products = {
        p.pk: p.name_en or p.name_it  # the portal shows English (D0012)
        for p in Product.objects.filter(pk__in=_int_ids(ids["catalogue.product"])).only(
            "name_it", "name_en"
        )
    }
    suppliers = {
        s.pk: s.name
        for s in Supplier.objects.filter(pk__in=_int_ids(ids["stock.supplier"])).only("name")
    }
    coupons = {
        c.pk: c.code
        for c in Coupon.objects.filter(pk__in=_int_ids(ids["marketing.coupon"])).only("code")
    }
    offers = {
        o.pk: o.title_en
        for o in Offer.objects.filter(pk__in=_int_ids(ids["marketing.offer"])).only("title_en")
    }
    banners = {
        b.pk: b.name
        for b in Banner.objects.filter(pk__in=_int_ids(ids["content.banner"])).only("name")
    }
    pages = {
        p.pk: str(SystemKey(p.key).label) if p.kind == PageKind.SYSTEM else p.title_it or p.slug
        for p in Page.objects.filter(pk__in=_int_ids(ids["content.page"])).only(
            "kind", "key", "title_it", "slug"
        )
    }
    out: dict[int, ObjectRef] = {}
    for r in rows:
        ref = _ref(r, orders, products, suppliers, people, coupons, offers, banners, pages)
        if ref:
            out[r.pk] = ref
    return out


def _ref(
    r: ActivityLog,
    orders: dict[int, str],
    products: dict[int, str],
    suppliers: dict[int, str],
    people: dict[int, User],
    coupons: dict[int, str],
    offers: dict[int, str],
    banners: dict[int, str],
    pages: dict[int, str],
) -> ObjectRef | None:
    kind, oid = r.object_type, r.object_id
    num = int(oid) if _ID.fullmatch(oid) else None
    if num is None:
        return None
    if kind == "orders.order":
        if num in orders:
            return ObjectRef(orders[num], _url("order_detail", number=orders[num]))
        return ObjectRef(_("Order #%(id)s") % {"id": num})
    if kind == "catalogue.product":
        if num in products:
            return ObjectRef(products[num], _url("product_edit", product_id=num))
        return ObjectRef(_("Product #%(id)s") % {"id": num})
    if kind in ("catalogue.variant", "stock.variant"):
        return ObjectRef(_("Variant #%(id)s") % {"id": num})
    if kind == "stock.supplier":
        if num in suppliers:
            return ObjectRef(suppliers[num], _url("supplier_edit", supplier_id=num))
        return ObjectRef(_("Supplier #%(id)s") % {"id": num})
    if kind == "stock.purchase":
        return ObjectRef(
            _("Purchase #%(id)s") % {"id": num}, _url("purchase_detail", purchase_id=num)
        )
    if kind == "stock.purchase_return":
        return ObjectRef(
            _("Purchase return #%(id)s") % {"id": num},
            _url("purchase_return_detail", return_id=num),
        )
    if kind == "marketing.coupon":
        if num in coupons:
            return ObjectRef(coupons[num], _url("coupon_detail", coupon_id=num))
        return ObjectRef(_("Coupon #%(id)s") % {"id": num})
    if kind == "marketing.offer":
        if num in offers:
            return ObjectRef(offers[num], _url("offer_detail", offer_id=num))
        return ObjectRef(_("Offer #%(id)s") % {"id": num})  # a deleted offer: no link
    if kind == "content.banner":
        if num in banners:
            return ObjectRef(banners[num], _url("banner_edit", banner_id=num))
        return ObjectRef(_("Banner #%(id)s") % {"id": num})  # a deleted banner: no link
    if kind == "content.page":
        if num in pages:
            return ObjectRef(pages[num], _url("page_edit", page_id=num))
        return ObjectRef(_("Page #%(id)s") % {"id": num})  # a deleted page: no link
    if kind == "accounts.user":
        person = people.get(num)
        if person is not None:
            return ObjectRef(person.full_name or person.email, _url("user_edit", user_id=num))
        return ObjectRef(_("Customer #%(id)s") % {"id": num}, _url("customer_detail", user_id=num))
    return None
