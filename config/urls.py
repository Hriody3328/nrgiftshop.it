from django.conf import settings
from django.conf.urls.i18n import i18n_patterns
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import URLResolver, include, path, re_path
from django.urls.resolvers import RoutePattern
from django.views.decorators.csrf import csrf_exempt

from apps.accounts.views import password_reset, signup_closed
from apps.core.robots import robots_txt
from apps.core.views.private_media import private_media


class _GoogleOffPattern(RoutePattern):
    """Matches `accounts/google/` only while Google sign-in is NOT configured. The check runs per
    request (not at import), so tests can flip `GOOGLE_OAUTH_CONFIGURED` with override_settings.
    Without an `APP`, allauth's `get_app` raises (500) on every Google URL (R13)."""

    def match(self, path: str):  # type: ignore[no-untyped-def]
        if settings.GOOGLE_OAUTH_CONFIGURED:
            return None
        return super().match(path)


_google_off = URLResolver(
    _GoogleOffPattern("accounts/google/", is_endpoint=False),
    [re_path(r"", signup_closed)],
)

handler404 = "apps.core.views.errors.not_found"
handler403 = "apps.core.views.errors.forbidden"
handler500 = "apps.core.views.errors.server_error"

urlpatterns = [
    path("robots.txt", robots_txt, name="robots_txt"),  # plan-015 C6
    path("", include("apps.storefront.urls_root")),  # /sitemap.xml, /favicon.ico
    path("i18n/", include("django.conf.urls.i18n")),  # POST /i18n/setlang/
    # Signup stays closed until plan-007: answer 404 before allauth's own route.
    path("accounts/signup/", signup_closed),
    # No self-service email change (plan-017 A1): the owner edits staff emails. Same 404 view.
    path("accounts/email/", signup_closed),
    # Customers join and sign in through Google on the shop login page only (plan-007 F02): the
    # allauth signup, connections and One Tap routes answer 404. One Tap is csrf_exempt upstream,
    # so its 404 must not turn into a CSRF 403.
    path("accounts/3rdparty/", signup_closed),
    path("accounts/3rdparty/signup/", signup_closed),
    path("accounts/social/signup/", signup_closed),
    path("accounts/social/connections/", signup_closed),
    path("accounts/google/login/token/", csrf_exempt(signup_closed)),
    _google_off,
    path("accounts/password/reset/", password_reset),  # before allauth's own
    path("accounts/", include("allauth.urls")),
    path("payments/", include("apps.payments.urls")),  # JSON only, outside i18n_patterns
    path("fulfilment/", include("apps.fulfilment.urls")),  # Sendcloud webhook, JSON only
    path("portal/telegram/", include("apps.notify.urls")),
    path("portal/media/<path:path>", private_media, name="private_media"),
    path("portal/", include("apps.portal.urls")),
    path("", include("apps.core.urls")),  # /healthz
    path(settings.ADMIN_URL, admin.site.urls),
]

urlpatterns += i18n_patterns(
    path("", include("apps.storefront.urls")),
    prefix_default_language=True,
)

if settings.DEBUG:
    # Dev only: in production Caddy serves /media/ from the public storage.
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT / "public")
