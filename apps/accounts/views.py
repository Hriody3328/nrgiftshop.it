from typing import Any

from allauth.account.views import PasswordResetView
from allauth.core import ratelimit
from django.http import Http404, HttpRequest, HttpResponse

from apps.core.hosts import face


def signup_closed(request: HttpRequest) -> HttpResponse:
    raise Http404


class SitePasswordResetView(PasswordResetView):
    """allauth's page, with the limit per address counted for each site on its own: asking on the
    shop (which mails no staff) must not use up a staff member's request on the portal."""

    def form_valid(self, form: Any) -> HttpResponse:
        email = form.cleaned_data["email"].lower()
        limited = ratelimit.consume_or_429(
            self.request, action="reset_password", key=f"{face(self.request)}:{email}"
        )
        if limited:
            return limited
        form.save(self.request)
        return super(PasswordResetView, self).form_valid(form)


password_reset = SitePasswordResetView.as_view()
