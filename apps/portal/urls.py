from django.urls import URLPattern, URLResolver, path

from . import account_password, views
from .activity.urls import urlpatterns as activity_urlpatterns
from .catalogue.urls import urlpatterns as catalogue_urlpatterns
from .content.urls import urlpatterns as content_urlpatterns
from .customers.urls import urlpatterns as customers_urlpatterns
from .dashboard.urls import urlpatterns as dashboard_urlpatterns
from .marketing.urls import urlpatterns as marketing_urlpatterns
from .orders.urls import urlpatterns as orders_urlpatterns
from .payments.urls import urlpatterns as payments_urlpatterns
from .returns.urls import urlpatterns as returns_urlpatterns
from .sales.urls import urlpatterns as sales_urlpatterns
from .shopsettings.urls import urlpatterns as shopsettings_urlpatterns
from .stock.urls import urlpatterns as stock_urlpatterns
from .team.urls import urlpatterns as team_urlpatterns

app_name = "portal"

urlpatterns: list[URLPattern | URLResolver] = [
    path("", views.PortalHomeView.as_view(), name="home"),
    path("account/password/", account_password.password_change, name="password_change"),
    path("account/password/reset/", account_password.password_reset, name="password_reset"),
    *dashboard_urlpatterns,
    *catalogue_urlpatterns,
    *shopsettings_urlpatterns,
    *team_urlpatterns,
    *stock_urlpatterns,
    *payments_urlpatterns,
    *orders_urlpatterns,
    *sales_urlpatterns,
    *returns_urlpatterns,
    *customers_urlpatterns,
    *marketing_urlpatterns,
    *content_urlpatterns,
    *activity_urlpatterns,
    # Keep last: one empty page per menu item (slug is looked up in menu.py, unknown -> 404).
    path("<slug:slug>/", views.PortalSectionView.as_view(), name="section"),
]
