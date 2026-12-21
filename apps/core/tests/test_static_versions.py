"""Static URLs of scripts and styles carry a content version (Caddy caches /static/ as immutable).

Without it a browser kept an old sidebar.js after a change: boosted page changes (D0011) then
left the new menu without click handlers until a hard refresh.
"""

import hashlib
import re

import pytest
from django.conf import settings

import config.storage
from apps.core.templatetags import core_tags
from config.settings import base
from config.storage import VersionedStaticFilesStorage

VERSION = re.compile(r"\?v=[0-9a-f]{12}$")


@pytest.fixture(autouse=True)
def fresh_versions():
    config.storage._versions.clear()
    core_tags._debug_memo.clear()
    yield
    config.storage._versions.clear()
    core_tags._debug_memo.clear()


@pytest.fixture
def static_dir(tmp_path, settings):
    """A static folder of our own, searched first."""
    settings.STATICFILES_DIRS = [str(tmp_path), *settings.STATICFILES_DIRS]
    (tmp_path / "t").mkdir()
    return tmp_path / "t"


def test_every_environment_uses_the_versioned_storage():
    assert base.STORAGES["staticfiles"]["BACKEND"] == "config.storage.VersionedStaticFilesStorage"


def test_script_and_style_urls_carry_their_content_digest():
    storage = VersionedStaticFilesStorage()
    url = storage.url("portal/sidebar.js")
    source = settings.BASE_DIR / "static" / "portal" / "sidebar.js"
    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:12]
    assert url == f"/static/portal/sidebar.js?v={digest}"
    assert VERSION.search(storage.url("shared/nav.css"))
    assert VERSION.search(storage.url("vendor/htmx.min.js"))


def test_fonts_and_images_keep_their_plain_url():
    """CSS refers to them by relative path; a preload must use the very same URL."""
    storage = VersionedStaticFilesStorage()
    font = "storefront/fonts/inter-latin-400-normal.woff2"
    assert storage.url(font) == f"/static/{font}"
    assert storage.url("storefront/img/logo-120.webp") == "/static/storefront/img/logo-120.webp"


def test_a_missing_file_gets_no_version():
    assert VersionedStaticFilesStorage().url("nope/missing.js") == "/static/nope/missing.js"


def test_an_edited_file_gets_a_new_url_in_debug(static_dir, settings):
    settings.DEBUG = True
    script = static_dir / "a.js"
    script.write_text("one();")
    storage = VersionedStaticFilesStorage()
    first = storage.url("t/a.js")
    assert first == storage.url("t/a.js")  # stable while the file is the same
    script.write_text("two(); // longer")
    second = storage.url("t/a.js")
    assert VERSION.search(first) and VERSION.search(second) and first != second


def test_production_reads_each_file_once(static_dir, settings):
    settings.DEBUG = False
    script = static_dir / "b.js"
    script.write_text("one();")
    storage = VersionedStaticFilesStorage()
    first = storage.url("t/b.js")
    script.write_text("two(); // longer")  # a deploy restarts the workers
    assert storage.url("t/b.js") == first


def test_debug_asset_version_follows_an_edit(static_dir, settings):
    """nav.js loads the next page normally when this changes: an open tab never keeps old JS."""
    settings.DEBUG = True
    style = static_dir / "c.css"
    style.write_text("a{}")
    first = core_tags.asset_version()
    assert re.fullmatch(r"[0-9a-f]{12}", first)
    style.write_text("a{color:red}")
    core_tags._debug_memo.clear()  # the memo lasts a second
    assert core_tags.asset_version() != first
