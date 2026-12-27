class ContactInvalid(Exception):
    """The contact message breaks a rule the form should have caught (the view answers 422)."""


class BannerError(Exception):
    """Base of the banner errors; `status` is the HTTP status the view answers."""

    status = 400
    message = "This action is not possible."

    def __init__(self, message: str = "") -> None:
        self.message = message or self.message
        super().__init__(self.message)


class BannerNotFound(BannerError):
    status = 404
    message = "This banner does not exist any more."


class NotOwner(BannerError):
    status = 403
    message = "This action is for the owner only."


class StaleBanner(BannerError):
    status = 409
    message = "This banner changed since you opened it."


class BannerStateError(BannerError):
    status = 409
    message = "This is not possible in the banner's current state."


class BannerInvalid(BannerError):
    """Field errors: `errors` maps a `BannerInput` field name to its messages."""

    status = 422
    message = "Check the fields below."

    def __init__(self, errors: dict[str, list[str]]) -> None:
        self.errors = errors
        super().__init__()


class PageError(Exception):
    """Base of the content page errors; `status` is the HTTP status the view answers."""

    status = 400
    message = "This action is not possible."

    def __init__(self, message: str = "") -> None:
        self.message = message or self.message
        super().__init__(self.message)


class PageNotFound(PageError):
    status = 404
    message = "This page does not exist any more."


class StalePage(PageError):
    status = 409
    message = "This page changed since you opened it."


class PageStateError(PageError):
    status = 409
    message = "This is not possible in the page's current state."


class PageInvalid(PageError):
    """Field errors: `errors` maps a `PageInput` field name (or "effective_from") to messages."""

    status = 422
    message = "Check the fields below."

    def __init__(self, errors: dict[str, list[str]]) -> None:
        self.errors = errors
        super().__init__()
