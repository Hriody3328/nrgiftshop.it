from django.apps import AppConfig


class MarketingConfig(AppConfig):
    name = "apps.marketing"
    label = "marketing"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        # marketing sits above orders (pricing registry), the catalogue (delete blocker) and
        # accounts (privacy registry); none of them imports it.
        from apps.accounts import privacy as accounts_privacy
        from apps.catalogue import hooks as catalogue_hooks
        from apps.orders import pricing_providers

        from . import checks, facts
        from .catalogue_hooks import variants_on_live_coupons
        from .privacy import MarketingSection
        from .provider import CouponProvider

        checks.register_checks()
        pricing_providers.register_provider("coupon", CouponProvider())
        pricing_providers.register_facts_loader("coupon", facts.load_coupon_facts)
        catalogue_hooks.register_delete_blocker(variants_on_live_coupons)
        accounts_privacy.register_section(MarketingSection())
