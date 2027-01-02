"""`demo_site`: True on the public test site, for the notice at the top of every page."""

from django.conf import settings
from django.http import HttpRequest


def demo_site(request: HttpRequest) -> dict[str, bool]:
    return {"demo_site": settings.DEMO_SITE}
