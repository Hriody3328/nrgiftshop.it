"""About and Privacy: template text until plan-009 brings editable pages."""

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_safe


def about(request: HttpRequest) -> HttpResponse:
    return render(request, "storefront/about.html", {"page_key": "about"})


def privacy(request: HttpRequest) -> HttpResponse:
    return render(request, "storefront/privacy.html", {"page_key": "privacy"})


@require_safe
def terms(request: HttpRequest) -> HttpResponse:
    return render(request, "storefront/terms.html", {"page_key": "terms"})
