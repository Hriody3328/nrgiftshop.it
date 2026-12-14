"""About and Privacy: template text until plan-009 brings editable pages."""

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render


def about(request: HttpRequest) -> HttpResponse:
    return render(request, "storefront/about.html", {"page_key": "about"})


def privacy(request: HttpRequest) -> HttpResponse:
    return render(request, "storefront/privacy.html", {"page_key": "privacy"})
