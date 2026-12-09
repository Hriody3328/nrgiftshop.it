from collections.abc import Iterable
from urllib.parse import urlsplit

import requests
from django.conf import settings

from .protocol import ImageFetchError

TIMEOUT = (5, 20)  # connect, read (seconds)
CHUNK = 64 * 1024


class RequestsImageFetcher:
    """HTTPS only, host allowlist, no redirects, timeouts, streamed with a byte cap."""

    def __init__(
        self, *, allowed_hosts: Iterable[str] | None = None, max_bytes: int | None = None
    ) -> None:
        hosts = settings.IMAGE_FETCH_ALLOWED_HOSTS if allowed_hosts is None else allowed_hosts
        self.allowed_hosts = {h.lower() for h in hosts}
        self.max_bytes = int(settings.PRODUCT_IMAGE_MAX_BYTES if max_bytes is None else max_bytes)

    def _check_url(self, url: str) -> None:
        parts = urlsplit(url)
        if parts.scheme != "https":
            raise ImageFetchError("Only https URLs are allowed.")
        if (parts.hostname or "").lower() not in self.allowed_hosts:
            raise ImageFetchError("Host is not on the allowlist.")
        if parts.username or parts.password:
            raise ImageFetchError("Credentials in the URL are not allowed.")

    def fetch(self, url: str) -> bytes:
        self._check_url(url)
        try:
            with requests.get(url, stream=True, timeout=TIMEOUT, allow_redirects=False) as resp:
                if resp.status_code != 200:
                    raise ImageFetchError(f"Unexpected HTTP status {resp.status_code}.")
                declared = resp.headers.get("Content-Length", "")
                if declared.isdigit() and int(declared) > self.max_bytes:
                    raise ImageFetchError("The image is too large.")
                body = bytearray()
                for chunk in resp.iter_content(chunk_size=CHUNK):
                    body.extend(chunk)
                    if len(body) > self.max_bytes:
                        raise ImageFetchError("The image is too large.")
        except requests.RequestException as exc:
            raise ImageFetchError(f"Download failed: {type(exc).__name__}") from None
        return bytes(body)
