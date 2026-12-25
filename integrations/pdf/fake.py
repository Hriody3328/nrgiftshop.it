from .protocol import PdfError


class FakePdfRenderer:
    """Records the documents in a class-level list so tests can read them from any instance."""

    rendered: list[str] = []
    fail: type[PdfError] | None = None

    @classmethod
    def reset(cls) -> None:
        cls.rendered = []
        cls.fail = None

    def render(self, html: str) -> bytes:
        failure = type(self).fail
        if failure is not None:
            raise failure("FakeFailure")
        type(self).rendered.append(html)
        return b"%PDF-1.7\n%fake\n"
