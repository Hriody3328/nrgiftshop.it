"""Properties of the page sanitiser on arbitrary and tag-soup input."""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from apps.content.page_html import FULL, MINI, sanitize

from .test_page_html import IMAGES, IMG, assert_safe

PIECES = [
    "<p>", "</p>", "<div>", "</div>", "<h2>", "</h2>", "<ul>", "</ul>", "<ol>", "<li>", "</li>",
    "<b>", "</b>", "<em>", "</em>", "<br>", "<a href='/it/x/'>", "<a href='javascript:1'>",
    "<a href='https://e.test/?a=1&b=\"'>", "</a>", "<blockquote>", "</blockquote>",
    f"<img src='{IMG}' alt='<\"&' width=3 height=4>", "<script>", "</script>", "<style>",
    "<svg>", "</svg>", "<meta>", "<!--", "-->", "<![", "]>", "<", ">", "&", "&lt;", "&#13;",
    "&nbsp;", " ", "\n", "\r", "\x00", "a", "b c", "[email]", "=", '"', "'", "/",
    "<p class=MsoListParagraph>", "<span style='mso-list:Ignore'>", "</span>", "<table><td>",
]  # fmt: skip
SOUP = st.one_of(st.lists(st.sampled_from(PIECES), max_size=40).map("".join), st.text(max_size=80))


@pytest.mark.parametrize("images", [IMAGES, None], ids=["db", "render"])
@pytest.mark.parametrize("profile", [FULL, MINI])
@settings(max_examples=300, deadline=None)
@given(raw=SOUP)
def test_output_is_safe_and_stable(profile, images, raw):
    cleaned = sanitize(raw, profile=profile, images=images)
    assert_safe(cleaned.html)
    again = sanitize(cleaned.html, profile=profile, images=images)
    assert again == cleaned
    assert again.problems == ()


@settings(max_examples=200, deadline=None)
@given(text=st.text(alphabet="<>&\"' ab;#/!-", max_size=40))
def test_text_is_always_escaped(text):
    escaped = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    out = sanitize(f"<p>{escaped}</p>").html
    assert "<" not in out.removeprefix("<p>").removesuffix("</p>\n")
