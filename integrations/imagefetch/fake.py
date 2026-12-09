from .protocol import ImageFetchError


class FakeImageFetcher:
    """Serves canned bytes without a network. `fail` makes every call (or the listed URLs) fail."""

    def __init__(self, data: bytes = b"", *, fail: bool | set[str] = False) -> None:
        self.data = data
        self.fail = fail
        self.calls: list[str] = []

    def fetch(self, url: str) -> bytes:
        self.calls.append(url)
        if self.fail is True or (isinstance(self.fail, set) and url in self.fail):
            raise ImageFetchError("fake fetch failure")
        return self.data
