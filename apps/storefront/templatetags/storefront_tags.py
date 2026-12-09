from django import template
from django.conf import settings
from django.http import HttpRequest
from django.urls import translate_url

register = template.Library()


@register.simple_tag(takes_context=True)
def hreflang_links(context: template.Context) -> list[tuple[str, str]]:
    """(language code, absolute URL) of the current page in every site language.

    The default language (`LANGUAGE_CODE`) comes first so it can serve as `x-default`.
    """
    request: HttpRequest | None = context.get("request")
    if request is None or request.resolver_match is None:  # no alternates on error pages
        return []
    path = request.get_full_path()
    codes = sorted(
        (code for code, _ in settings.LANGUAGES), key=lambda c: c != settings.LANGUAGE_CODE
    )
    return [(code, request.build_absolute_uri(translate_url(path, code))) for code in codes]
