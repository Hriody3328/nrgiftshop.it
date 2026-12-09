from django.contrib.admin.apps import AdminConfig


class OwnerAdminConfig(AdminConfig):
    """Replaces django.contrib.admin so `admin.site` is the owner-only site."""

    default_site = "apps.accounts.sites.OwnerAdminSite"
