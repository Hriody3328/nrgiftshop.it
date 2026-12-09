from django.http import Http404, HttpRequest, HttpResponse


def signup_closed(request: HttpRequest) -> HttpResponse:
    raise Http404
