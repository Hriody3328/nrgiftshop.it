"""Storage backends."""

import hashlib
import os

from django.conf import settings
from django.contrib.staticfiles import finders
from django.contrib.staticfiles.storage import StaticFilesStorage
from django.core.files.storage import FileSystemStorage

VERSIONED_SUFFIXES = (".js", ".css")

# static name -> ((mtime_ns, size), digest); the stamp lets DEBUG see a file that was edited
_versions: dict[str, tuple[tuple[int, int], str]] = {}


def static_file_version(name: str) -> str:
    """A short digest of the static file's content ("" when the file is not found).

    The source file is read (what runserver serves and collectstatic copies, so every worker and
    every host agree). Production computes it once per process; DEBUG checks the file's mtime and
    size on every call, so an edited file gets a new version at once.
    """
    cached = _versions.get(name)
    if cached and not settings.DEBUG:
        return cached[1]
    found = finders.find(name)
    path = found if isinstance(found, str) else None
    if path is None:
        return ""
    try:
        stat = os.stat(path)
    except OSError:
        return ""
    stamp = (stat.st_mtime_ns, stat.st_size)
    if cached and cached[0] == stamp:
        return cached[1]
    with open(path, "rb") as handle:
        version = hashlib.sha256(handle.read()).hexdigest()[:12]
    _versions[name] = (stamp, version)
    return version


class VersionedStaticFilesStorage(StaticFilesStorage):
    """Static URLs of code files (`.js`, `.css`) end in `?v=<content digest>`.

    The file names are not hashed, and Caddy serves /static/ with `Cache-Control: immutable` for a
    year (in development the browser's heuristic cache does much the same). Without a version a
    browser keeps running an old script after a change: pages change without a reload (D0011), so
    an old sidebar.js left the new menu without its click handlers until a hard refresh. The digest
    only changes when the file does, so every version has its own URL and caches stay valid.

    Fonts and images keep their plain URL: the CSS refers to them by relative path, and a
    `<link rel="preload">` must use the same URL as the CSS for the browser to reuse it.
    """

    def url(self, name: str | None) -> str:
        url = super().url(name)
        if not name or "?" in url or not name.endswith(VERSIONED_SUFFIXES):
            return url
        version = static_file_version(name)
        return f"{url}?v={version}" if version else url


class PrivateFileSystemStorage(FileSystemStorage):
    """Files outside the web root; never reachable by URL (served by a permission-checked view)."""

    @property
    def base_url(self) -> None:  # type: ignore[override]
        return None

    def url(self, name: str | None) -> str:
        raise ValueError("Private files have no public URL; serve them through a view.")
