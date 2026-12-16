from django.conf import settings
from django.conf.urls.i18n import i18n_patterns
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from apps.accounts.views import signup_closed
from apps.core.views.private_media import private_media

urlpatterns = [
    path("i18n/", include("django.conf.urls.i18n")),  # POST /i18n/setlang/
    # Signup stays closed until plan-007: answer 404 before allauth's own route.
    path("accounts/signup/", signup_closed),
    # No self-service email change (plan-017 A1): the owner edits staff emails. Same 404 view.
    path("accounts/email/", signup_closed),
    path("accounts/", include("allauth.urls")),
    path("payments/", include("apps.payments.urls")),  # JSON only, outside i18n_patterns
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
