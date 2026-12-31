"""Storefront addresses outside the language prefix (included by `config.urls`)."""

from django.urls import path

from .views import seo

urlpatterns = [
    path("sitemap.xml", seo.sitemap, name="sitemap"),
    path("favicon.ico", seo.favicon, name="favicon"),
]
