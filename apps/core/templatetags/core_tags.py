"""Template tags shared by every site shell."""

import hashlib
import os
import time
from collections.abc import Iterator
from functools import lru_cache

from django import template
from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.files.storage import Storage

register = template.Library()

ASSET_SUFFIXES = (".js", ".css")
DEBUG_RECHECK_SECONDS = 1.0
_debug_memo: dict[str, tuple[float, str]] = {}


def _asset_files() -> Iterator[tuple[str, Storage]]:
    for finder in finders.get_finders():
        for path, storage in sorted(finder.list([]), key=lambda item: item[0]):
            if path.endswith(ASSET_SUFFIXES):
                yield path, storage


@lru_cache(maxsize=1)
def _asset_version() -> str:
    """A short digest of every JS / CSS static file. Pages change without a reload (D0011), so an
    open tab would keep old scripts after a deploy: nav.js compares this value between the page it
    shows and the page it receives, and loads the new page normally when they differ. Computed
    once per process from the file contents, so every worker agrees."""
    digest = hashlib.sha256()
    for path, storage in _asset_files():
        digest.update(path.encode())
        with storage.open(path) as handle:
            digest.update(handle.read())
    return digest.hexdigest()[:12]


def _debug_asset_version() -> str:
    """DEBUG: the same idea from file times and sizes, looked at again after a second, so an edited
    script makes the open tab load its next page normally (no stale JS in development either)."""
    now = time.monotonic()
    memo = _debug_memo.get("v")
    if memo and now - memo[0] < DEBUG_RECHECK_SECONDS:
        return memo[1]
    digest = hashlib.sha256()
    for path, storage in _asset_files():
        stat = os.stat(storage.path(path))
        digest.update(f"{path}:{stat.st_mtime_ns}:{stat.st_size};".encode())
    version = digest.hexdigest()[:12]
    _debug_memo["v"] = (now, version)
    return version


@register.simple_tag
def asset_version() -> str:
    return _debug_asset_version() if settings.DEBUG else _asset_version()
