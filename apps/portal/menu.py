"""Portal navigation as data (BRD 08 section 6). One place decides who sees which item."""

from collections.abc import Iterator
from dataclasses import dataclass

from django.utils.functional import Promise
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import Role

ALL = (Role.OWNER, Role.STAFF)
OWNER_ONLY = (Role.OWNER,)

PORTAL_PREFIX = "/portal/"


ICONS: dict[str, str] = {
    "home": "home", "orders": "orders", "deliveries": "truck", "returns": "undo",
    "customers": "users", "reviews": "star", "counter-sale": "receipt",
    "products": "gift", "categories": "grid", "banners": "image", "pages": "file",
    "offers": "percent", "coupons": "ticket",
    "stock": "stock", "purchases": "cart", "suppliers": "factory",
    "adjustments": "sliders", "damaged": "alert",
    "reports-sales": "chart", "reports-dues": "clock", "reports-cash": "cash",
    "reports-stock": "layers", "reports-purchases": "clipboard",
    "reports-profit": "trend", "reports-rate-change": "swap", "reports-tax-free": "file",
    "settings-payments": "card", "settings-shipping": "pin", "settings-shop": "store",
    "users": "user-shield", "telegram": "send", "ai-chat": "chat", "activity-log": "history",
    "new-purchase": "cart", "record-payment": "cash", "new-offer": "percent",
    "new-coupon": "ticket", "new-product": "gift", "counter-sale-new": "receipt",
}  # fmt: skip


GROUP_ICONS: dict[str, str] = {
    "sales": "cash", "catalogue": "gift", "marketing": "percent",
    "stock": "stock", "reports": "chart", "settings": "sliders",
}  # fmt: skip


@dataclass(frozen=True)
class MenuItem:
    key: str
    label: str | Promise
    roles: tuple[str, ...] = ALL
    plan: str = ""  # the plan that builds the real page, shown on the empty page
    path: str = ""  # literal URL for pages that live elsewhere (e.g. Telegram link)
    icon: str = "dot"

    @property
    def icon_name(self) -> str:
        """Icon shown before the label in the sidebar (see `partials/icon.html`)."""
        return ICONS.get(self.key, self.icon)

    @property
    def url(self) -> str:
        return self.path or f"{PORTAL_PREFIX}{self.key}/"

    @property
    def built(self) -> bool:
        """The real page exists. An item without a path only has the "coming soon" page, so it
        stays out of the menu until its plan gives it a path (plan-015 C1)."""
        return bool(self.path)

    def visible_to(self, role: str) -> bool:
        return role in self.roles


@dataclass(frozen=True)
class MenuGroup:
    key: str
    label: str | Promise
    items: tuple[MenuItem, ...]

    @property
    def icon_name(self) -> str:
        """Icon of the group heading in the sidebar (and in the hidden icon rail)."""
        return GROUP_ICONS.get(self.key, "dot")


HOME = MenuItem("home", _("Home"), plan="plan-008", path=PORTAL_PREFIX, icon="home")

GROUPS: tuple[MenuGroup, ...] = (
    MenuGroup(
        "sales",
        _("Sales"),
        (
            MenuItem(
                "orders",
                _("Orders & sales"),
                plan="plan-008",
                icon="orders",
                path="/portal/orders/",
            ),
            MenuItem(
                "deliveries",
                _("Today's deliveries"),
                plan="plan-008",
                path="/portal/deliveries/",
            ),
            MenuItem("returns", _("Returns"), plan="plan-012", path="/portal/returns/"),
            MenuItem("customers", _("Customers"), plan="plan-008", path="/portal/customers/"),
            MenuItem("reviews", _("Reviews"), plan="plan-013"),
            MenuItem(
                "counter-sale", _("Counter sale"), plan="plan-008", path="/portal/counter-sale/"
            ),
            MenuItem(
                "payments-review",
                _("Needs review"),
                OWNER_ONLY,
                plan="plan-006",
                path="/portal/payments/review/",
                icon="alert",
            ),
        ),
    ),
    MenuGroup(
        "catalogue",
        _("Catalogue"),
        (
            MenuItem("products", _("Products"), plan="plan-002", path="/portal/products/"),
            MenuItem(
                "categories",
                _("Categories"),
                OWNER_ONLY,
                plan="plan-002",
                path="/portal/categories/",
            ),
            MenuItem(
                "banners",
                _("Home & banners"),
                OWNER_ONLY,
                plan="plan-009",
                path="/portal/banners/",
            ),
            MenuItem("pages", _("Pages"), OWNER_ONLY, plan="plan-009", path="/portal/pages/"),
        ),
    ),
    MenuGroup(
        "marketing",
        _("Marketing"),
        (
            MenuItem("offers", _("Offers"), OWNER_ONLY, path="/portal/offers/"),
            MenuItem("coupons", _("Coupons"), plan="plan-011", path="/portal/coupons/"),
        ),
    ),
    MenuGroup(
        "stock",
        _("Stock"),
        (
            MenuItem("stock", _("Stock"), plan="plan-004", icon="stock", path="/portal/stock/"),
            MenuItem("purchases", _("Purchases"), plan="plan-004", path="/portal/purchases/"),
            MenuItem("suppliers", _("Suppliers"), plan="plan-004", path="/portal/suppliers/"),
            MenuItem(
                "purchase-returns",
                _("Purchase returns"),
                OWNER_ONLY,
                plan="plan-021",
                path="/portal/purchase-returns/",
                icon="undo",
            ),
            MenuItem(
                "adjustments",
                _("Adjustments"),
                OWNER_ONLY,
                plan="plan-004",
                path="/portal/adjustments/",
            ),
            MenuItem("damaged", _("Damaged stock"), plan="plan-004", path="/portal/damaged/"),
        ),
    ),
    MenuGroup(
        "reports",
        _("Reports"),
        (
            MenuItem("reports-sales", _("Sales"), plan="plan-014"),
            MenuItem("reports-dues", _("Dues"), plan="plan-014"),
            MenuItem("reports-cash", _("Cash collection"), plan="plan-014"),
            MenuItem("reports-stock", _("Stock report"), plan="plan-014"),
            MenuItem("reports-purchases", _("Purchases report"), plan="plan-014"),
            MenuItem(
                "reports-stock-ledger",
                _("Stock ledger"),
                path="/portal/reports/stock-ledger/",
                icon="layers",
            ),
            MenuItem(
                "reports-price-changes",
                _("Price changes"),
                OWNER_ONLY,
                path="/portal/reports/price-changes/",
                icon="history",
            ),
            MenuItem(
                "reports-supplier-ledger",
                _("Supplier ledger"),
                OWNER_ONLY,
                path="/portal/reports/supplier-ledger/",
                icon="receipt",
            ),
            MenuItem(
                "reports-tax-free",
                _("Tax Free"),
                OWNER_ONLY,
                path="/portal/orders/tax-free/",
            ),
            MenuItem("reports-profit", _("Profit"), OWNER_ONLY, plan="plan-014"),
            MenuItem("reports-rate-change", _("Rate change"), OWNER_ONLY, plan="plan-014"),
        ),
    ),
    MenuGroup(
        "settings",
        _("Settings"),
        (
            MenuItem(
                "settings-payments",
                _("Payments"),
                OWNER_ONLY,
                plan="plan-017",
                path="/portal/settings-payments/",
            ),
            MenuItem(
                "settings-shipping",
                _("Shipping"),
                OWNER_ONLY,
                plan="plan-017",
                path="/portal/settings-shipping/",
            ),
            MenuItem(
                "settings-shop",
                _("Shop info"),
                OWNER_ONLY,
                plan="plan-017",
                path="/portal/settings-shop/",
            ),
            MenuItem("users", _("Users"), OWNER_ONLY, plan="plan-017", path="/portal/users/"),
            # Built by plan-001 WP8 (notify app); the path is fixed by the plan.
            MenuItem("telegram", _("Telegram alerts"), path="/portal/telegram/", plan="plan-001"),
            MenuItem("ai-chat", _("AI chat bot"), OWNER_ONLY, plan="plan-016"),
            MenuItem(
                "activity-log",
                _("Activity log"),
                OWNER_ONLY,
                plan="plan-008",
                path="/portal/activity-log/",
            ),
        ),
    ),
)

# Phone bottom bar: Home, Orders, + (quick add), Stock, More. Keys point into the data above.
BOTTOM_BAR_KEYS = ("home", "orders", "stock")

# "+" sheet (BRD 08 section 6). `key` is also the empty-page slug until the real page exists.
QUICK_ADD: tuple[MenuItem, ...] = (
    MenuItem("new-purchase", _("New purchase"), plan="plan-004", path="/portal/purchases/new/"),
    MenuItem(
        "record-payment", _("Record payment"), plan="plan-008", path="/portal/record-payment/"
    ),
    MenuItem("new-offer", _("New offer"), OWNER_ONLY, path="/portal/offers/new/"),
    MenuItem(
        "new-coupon", _("New coupon"), OWNER_ONLY, plan="plan-011", path="/portal/coupons/new/"
    ),
    MenuItem("new-product", _("New product"), plan="plan-002", path="/portal/products/new/"),
    MenuItem("counter-sale-new", _("Counter sale"), plan="plan-008", path="/portal/counter-sale/"),
)


def all_items() -> Iterator[MenuItem]:
    yield HOME
    for group in GROUPS:
        yield from group.items
    yield from QUICK_ADD


def find_item(key: str) -> MenuItem | None:
    """Item served by the generic 'coming soon' page (items with a literal path are excluded)."""
    for item in all_items():
        if item.key == key and not item.path:
            return item
    return None


def groups_for(role: str) -> list[MenuGroup]:
    """Groups with only the built items `role` may see; empty groups are dropped."""
    result = []
    for group in GROUPS:
        items = tuple(i for i in group.items if i.built and i.visible_to(role))
        if items:
            result.append(MenuGroup(group.key, group.label, items))
    return result


def bottom_bar_for(role: str) -> list[MenuItem]:
    by_key = {i.key: i for i in all_items()}
    return [by_key[k] for k in BOTTOM_BAR_KEYS if by_key[k].built and by_key[k].visible_to(role)]


def quick_add_for(role: str) -> list[MenuItem]:
    return [i for i in QUICK_ADD if i.built and i.visible_to(role)]
