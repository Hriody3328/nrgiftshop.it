from typing import Protocol


class ImageFetchError(Exception):
    """The image could not be downloaded (bad URL, host not allowed, network, too big)."""


class ImageFetcher(Protocol):
    def fetch(self, url: str) -> bytes:
        """Return the raw bytes behind `url`. Raise ImageFetchError on any failure."""
        ...
