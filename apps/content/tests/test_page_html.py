"""The page sanitiser (plan-009 slice B §3, F9). Pure: no database."""

import re
import time
from html.parser import HTMLParser
from urllib.parse import unquote

import pytest

from apps.content import live_fields, page_html
from apps.content.page_html import MINI, image_srcs, is_empty, parse, sanitize, text_of
from apps.content.services import pages
from apps.shop.models import ShopSettings

IMG = "/media/pages/" + "a" * 32 + ".webp"
IMG2 = "/media/pages/" + "b" * 32 + ".webp"
IMAGES = {IMG: (800, 600), IMG2: (400, 300)}
ALLOWED = {
    "p": set(),
    "h2": set(),
    "h3": set(),
    "strong": set(),
    "em": set(),
    "ul": set(),
    "ol": set(),
    "li": set(),
    "blockquote": set(),
    "br": set(),
    "a": {"href", "rel"},
    "img": {"src", "alt", "width", "height", "loading", "decoding"},
}
# the link rules written out again, so the checker does not trust the code it checks
_SAFE_HREF = re.compile(
    r"https://[^\s\\]+|mailto:[A-Za-z0-9._+\-]+@[A-Za-z0-9.\-]+|tel:[0-9 +()\-]+"
)
_SAFE_SRC = re.compile(r"/media/pages/[0-9a-f]{32}\.webp")


def _safe_href(value: str) -> bool:
    if _SAFE_HREF.fullmatch(value):
        return True
    path = unquote(value.split("?")[0].split("#")[0])
    return (
        value.startswith(("/it/", "/en/"))
        and "//" not in value
        and "\\" not in value
        and not any(c.isspace() for c in value)
        and not {".", ".."} & set(path.replace("\\", "/").split("/"))
    )


class _Check(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.bad: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag not in ALLOWED:
            self.bad.append(tag)
            return
        for name, value in attrs:
            if name not in ALLOWED[tag]:
                self.bad.append(f"{tag}[{name}]")
            elif (name == "href" and not _safe_href(value or "")) or (
                name == "src" and not _SAFE_SRC.fullmatch(value or "")
            ):
                self.bad.append(f"{tag}[{name}={value}]")

    def handle_comment(self, data):
        self.bad.append("comment")

    def handle_decl(self, decl):
        self.bad.append("decl")


def assert_safe(out: str) -> None:
    checker = _Check()
    checker.feed(out)
    checker.close()
    assert checker.bad == [], out


XSS = [
    "<script>alert(1)</script>",
    "<SCRIPT SRC=//evil.test/x.js></SCRIPT>",
    "<script/>alert(1)",
    "<img src=x onerror=alert(1)>",
    f'<img src="{IMG}" onerror="alert(1)">',
    '<a href="javascript:alert(1)">x</a>',
    '<a href="JaVaScRiPt:alert(1)">x</a>',
    '<a href="java&#x09;script:alert(1)">x</a>',
    '<a href="java&#10;script:alert(1)">x</a>',
    '<a href="java\tscript:alert(1)">x</a>',
    '<a href="java\r\nscript:alert(1)">x</a>',
    '<a href="&#106;&#97;vascript:alert(1)">x</a>',
    '<a href="&#x6A;avascript&colon;alert(1)">x</a>',
    '<a href="  \x01javascript:alert(1)">x</a>',
    '<a href="java\x00script:alert(1)">x</a>',
    '<a href="data:text/html;base64,PHNjcmlwdD4=">x</a>',
    '<a href="vbscript:msgbox(1)">x</a>',
    '<a href="//evil.test/">x</a>',
    '<a href="/\\evil.test/">x</a>',
    '<a href="/it/..%2f..%2fportal/">x</a>',
    '<a href="https:\\\\evil.test">x</a>',
    "<svg onload=alert(1)><circle/></svg>",
    "<svg><style><img src=x onerror=alert(1)></style></svg>",
    "<math><mi><a href=javascript:alert(1)>x</a></mi></math>",
    "<style>body{background:url(javascript:alert(1))}</style>",
    '<noscript><p title="</noscript><img src=x onerror=alert(1)>">',
    '<iframe src="https://evil.test"></iframe>',
    '<iframe srcdoc="<script>alert(1)</script>"></iframe>',
    "<p>ok</p><script",
    "<p>ok</p><script>alert(1)",
    "<!--[if gte IE 4]><script>alert(1)</script><![endif]-->",
    "<!--<img src=x onerror=alert(1)>-->",
    "<![CDATA[<script>alert(1)</script>]]>",
    "<![x<script>alert(1)</script>",
    '<base href="https://evil.test/">',
    '<form action="javascript:alert(1)"><button formaction="javascript:1">x</button></form>',
    '<input type="image" src="x" formaction="javascript:alert(1)">',
    f'<img src="{IMG}" srcset="x 1x, javascript:alert(1) 2x">',
    '<p style="width:expression(alert(1))">x</p>',
    '<div style="background:url(javascript:alert(1))" onclick="alert(1)">x</div>',
    '<body onload="alert(1)">x</body>',
    '<object data="javascript:alert(1)"></object>',
    '<embed src="javascript:alert(1)">',
    '<meta http-equiv="refresh" content="0;url=javascript:alert(1)">',
    '<link rel="stylesheet" href="https://evil.test/x.css">',
    "<template><script>alert(1)</script></template>",
    "<textarea></textarea><xmp><script>alert(1)</script></xmp>",
    '<a href="https://ok.test/" target="_blank" onmouseover="alert(1)" id="x">x</a>',
    "<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>",
    '<a href="/it/x"><script>alert(1)</script>">y</a>',
    "<div\x00 onclick=alert(1)>x</div>",
    "<<script>script>alert(1)<</script>/script>",
    "<plaintext><img src=x onerror=alert(1)>",
    "<noembed><img src=x onerror=alert(1)></noembed>",
    "<noframes><script>alert(1)</script></noframes>",
    "<p>a</p><title><img src=x onerror=alert(1)></title><p>b</p>",
    '<iframe/><a href="javascript:alert(1)">x</a>',
    "<svg/><img src=x onerror=alert(1)>",
    '<a href="/it/\\x">x</a>',
    '<a href="/it/%2e%2e/">x</a>',
    '<a href="https://shop.example.test@evil.test/it/">x</a>',
    '<a href="https://shop.example.test:8443/it/x/">x</a>',
    '<a href="https://shop.example.test./it/x/">x</a>',
    '<a href="MAILTO:a@b.test">x</a>',
    '<a href="mailto:a@b.test%0d%0aBcc:c@d.test">x</a>',
    '<a href="mailto:a%0d%0abcc@b.test">x</a>',
    '<a href="/it/a\u2028b">x</a>',
    '<a href="/it/a\u00a0b">x</a>',
    '<a href="https://evil.test/a\u2028b">x</a>',
    '<a href="https://evil.test/a&nbsp;b">x</a>',
]


@pytest.mark.parametrize("raw", XSS)
def test_xss_corpus(raw):
    for images in (IMAGES, None):
        cleaned = sanitize(raw, images=images)
        assert_safe(cleaned.html)
        assert "<script" not in cleaned.html
        assert sanitize(cleaned.html, images=images) == cleaned
    mini = sanitize(raw, profile=MINI)
    assert_safe(mini.html)
    assert sanitize(mini.html, profile=MINI) == mini


def test_void_elements_keep_the_rest():
    raw = '<p>a</p><meta charset="utf-8"><link rel=x><input><base><embed><p>b</p>'
    assert sanitize(raw).html == "<p>a</p>\n<p>b</p>\n"


@pytest.mark.parametrize(
    "tail", ["<script>x", "<style>x", "<iframe>x", "<script ", "<!-- x", "<noscript>"]
)
def test_unclosed_drops_the_rest(tail):
    assert sanitize(f"<p>a</p>{tail}<p>b</p>").html == "<p>a</p>\n"


def test_self_closed_raw_text_fails_closed():
    assert sanitize("<p>a</p><script/><p>b</p>").html == "<p>a</p>\n"


def test_lone_angle_bracket_is_text():
    assert sanitize("1 < 2 & 3").html == "<p>1 &lt; 2 &amp; 3</p>\n"
    assert sanitize("a <").html == "<p>a &lt;</p>\n"


def test_empty():
    cleaned = sanitize("  <p>&nbsp;</p><ul><li></li></ul><blockquote> </blockquote><br>")
    assert cleaned.html == ""
    assert is_empty(cleaned.html)
    assert not is_empty("<p>x</p>\n")
    assert not is_empty(sanitize(f'<img src="{IMG}">', images=IMAGES).html)


def test_tag_mapping_and_unwrap():
    raw = "<h1>T</h1><h5>S</h5><div><b>a</b> <i>b</i> <u>c</u> <font>d</font></div>"
    assert sanitize(raw).html == (
        "<h2>T</h2>\n<h3>S</h3>\n<p><strong>a</strong> <em>b</em> c d</p>\n"
    )
    table = "<table><tr><td>a</td><th>b</th></tr></table>"
    assert sanitize(table).html == "<p>a</p>\n<p>b</p>\n"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("text <strong>bold</strong>", "<p>text <strong>bold</strong></p>\n"),
        ("<p>a<p>b", "<p>a</p>\n<p>b</p>\n"),
        ("<p>a<h2>b</h2>c</p>", "<p>a</p>\n<h2>b</h2>\n<p>c</p>\n"),
        ("<p>a<br><br><br><br>b<br></p>", "<p>a<br><br>b</p>\n"),
        ("<p>  a \n\t b  </p>", "<p>a b</p>\n"),
        ("<p>a&nbsp;&nbsp;b</p>", "<p>a\xa0\xa0b</p>\n"),
        ("<ul><li>a<li>b</ul>", "<ul>\n<li>a</li>\n<li>b</li>\n</ul>"),
        ("<ul> x <li>a</li></ul>", "<ul>\n<li>x</li>\n<li>a</li>\n</ul>"),
        ("<ul><li><p>a</p><p>b</p></li></ul>", "<ul>\n<li>a<br>b</li>\n</ul>"),
        ("<ul><li><h2>a</h2></li></ul>", "<ul>\n<li>a</li>\n</ul>"),
        (
            "<ul><li>a</li><ul><li>b</li></ul></ul>",
            "<ul>\n<li>a<ul>\n<li>b</li>\n</ul></li>\n</ul>",
        ),
        (
            "<strong><p>a</p><p>b</p></strong>",
            "<p><strong>a</strong></p>\n<p><strong>b</strong></p>\n",
        ),
        ('<b style="font-weight:normal"><p>a</p></b>', "<p>a</p>\n"),
        ("<em><strong>x</strong></em>", "<p><strong><em>x</em></strong></p>\n"),
        ("<blockquote>a</blockquote>", "<blockquote><p>a</p></blockquote>\n"),
        (
            "<blockquote><blockquote>a</blockquote></blockquote>",
            "<blockquote><p>a</p></blockquote>\n",
        ),
    ],
)
def test_structure(raw, expected):
    out = sanitize(raw).html
    assert out.rstrip("\n") == expected.rstrip("\n")
    assert sanitize(out).html == out


def test_lists_at_most_three_deep():
    out = sanitize("<ul><li>1<ul><li>2<ul><li>3<ul><li>4</li></ul></li></ul></li></ul></li></ul>")
    assert out.html.count("<ul>") == 3
    assert "<li>3</li>\n<li>4</li>" in out.html
    assert sanitize(out.html) == out


def test_very_deep_input():
    out = sanitize("<div><em>" * 3000 + "x")
    assert text_of(out.html) == "x"


@pytest.mark.parametrize(
    ("href", "expected"),
    [
        ("https://example.test/a?b=1&c=2", "https://example.test/a?b=1&amp;c=2"),
        ("HTTPS://example.test/", "https://example.test/"),
        ("mailto:info@example.test", "mailto:info@example.test"),
        ("tel:+39 055 12-34 (5)", "tel:+39 055 12-34 (5)"),
        ("/it/contatti/", "/it/contatti/"),
        ("/en/shop/?q=a#top", "/en/shop/?q=a#top"),
        ("https://shop.example.test/it/contatti/", "/it/contatti/"),
        ("http://shop.example.test/en/faq/", "/en/faq/"),
        ("https://shop.example.test/", "https://shop.example.test/"),
        ("  https://example.test/x\n", "https://example.test/x"),
    ],
)
def test_links_kept(settings, href, expected):
    settings.SITE_URL = "https://shop.example.test"
    cleaned = sanitize(f'<a href="{href}">x</a>')
    rel = ' rel="noopener noreferrer"' if expected.startswith("https:") else ""
    assert cleaned.html == f'<p><a href="{expected}"{rel}>x</a></p>\n'
    assert cleaned.problems == ()


@pytest.mark.parametrize(
    "href",
    [
        "http://example.test/",
        "ftp://example.test/",
        "https:///x",
        "https://exa mple.test/",
        "https://example.test/" + "a" * 500,
        "mailto:not-an-email",
        "mailto:a@b.test?body=x",
        "tel:abc",
        "/portal/",
        "contatti",
        "#_ftn1",
    ],
)
def test_links_removed_and_reported(href):
    cleaned = sanitize(f'<a href="{href}">x</a>')
    assert cleaned.html == "<p>x</p>\n"
    assert len(cleaned.problems) == 1
    assert cleaned.problems[0].startswith("A link to ")


def test_link_without_href_and_nested_links():
    assert sanitize('<a name="x">x</a>').problems == ()
    out = sanitize('<a href="/it/a/">1 <a href="/it/b/">2</a></a>').html
    assert out == '<p><a href="/it/a/">1 2</a></p>\n'


def test_images_database_mode():
    raw = f'<p><img src="{IMG}" alt=\' A "q"  b \' width=1 height=1 class=x></p>'
    cleaned = sanitize(raw, images=IMAGES)
    assert cleaned.html == (
        f'<p><img src="{IMG}" alt="A &quot;q&quot; b" width="800" height="600" '
        'loading="lazy" decoding="async"></p>\n'
    )
    assert cleaned.image_urls == (IMG,)
    assert sanitize(cleaned.html, images=IMAGES) == cleaned
    gone = sanitize(raw, images={})
    assert gone.html == "" and gone.image_urls == () and gone.problems


def test_image_alt_is_cut():
    out = sanitize(f'<img src="{IMG}" alt="{"x" * 500}">', images=IMAGES).html
    assert f'alt="{"x" * 200}"' in out


def test_images_render_mode():
    good = f'<img src="{IMG}" width="10" height="20">'
    assert 'width="10" height="20"' in sanitize(good).html
    for bad in (
        f'<img src="{IMG}">',
        f'<img src="{IMG}" width="-1" height="2">',
        f'<img src="https://evil.test{IMG}" width="1" height="1">',
        '<img src="/media/pages/../x.webp" width="1" height="1">',
    ):
        cleaned = sanitize(bad)
        assert cleaned.html == "" and cleaned.problems


def test_image_srcs_and_order():
    raw = f'<img src="{IMG2}"><ul><li><img src="{IMG}"><img src="{IMG2}"></li></ul><img src=x>'
    assert image_srcs(raw) == (IMG2, IMG)
    assert sanitize(raw, images=IMAGES).image_urls == (IMG2, IMG)


def test_mini_drops_images_and_headings():
    raw = f'<h2>T</h2><blockquote>q</blockquote><img src="{IMG}"><ul><li>a</li></ul>'
    cleaned = sanitize(raw, profile=MINI, images=IMAGES)
    assert cleaned.html == "<p>T</p>\n<p>q</p>\n<ul>\n<li>a</li>\n</ul>\n"
    assert cleaned.problems and cleaned.image_urls == ()


def test_text_of():
    assert text_of("<p><strong>a</strong>b &amp; c<br>d</p>\n<p>e</p>\n") == "ab & c d e"


WORD = """<html xmlns:o="urn:schemas-microsoft-com:office:office">
<head><meta charset="utf-8"><title>Doc</title><style><!-- p.MsoNormal {margin:0} --></style>
<!--[if gte mso 9]><xml><o:OfficeDocumentSettings/></xml><![endif]--></head>
<body lang=IT><!--StartFragment-->
<h1 style='mso-outline-level:1'><span style='font-family:Arial'>Titolo<o:p></o:p></span></h1>
<p class=MsoNormal><b><span style='color:red'>Grassetto</span></b> e <i>corsivo</i>,
<a href="https://example.test/">link</a><o:p></o:p></p>
<p class=MsoNormal><o:p>&nbsp;</o:p></p>
<p class=MsoListParagraphCxSpFirst style='mso-list:l0 level1 lfo1'><![if !supportLists]><span
style='mso-list:Ignore'>·<span style='font:7.0pt "Times"'>&nbsp;&nbsp;</span></span><![endif]>
Uno<o:p></o:p></p>
<p class=MsoListParagraphCxSpLast style='mso-list:l0 level1 lfo1'><![if !supportLists]><span
style='mso-list:Ignore'>·<span>&nbsp;</span></span><![endif]>Due<o:p></o:p></p>
<!--EndFragment--></body></html>"""


def test_word_sample():
    cleaned = sanitize(WORD)
    assert cleaned.html == (
        "<h2>Titolo</h2>\n"
        "<p><strong>Grassetto</strong> e <em>corsivo</em>, "
        '<a href="https://example.test/" rel="noopener noreferrer">link</a></p>\n'
        "<ul>\n<li>Uno</li>\n<li>Due</li>\n</ul>\n"
    )
    assert sanitize(cleaned.html) == cleaned


def test_unclosed_head_ends_at_body():
    assert sanitize("<head><title>t</title><body><p>a</p>").html == "<p>a</p>\n"


def test_problems_are_not_repeated():
    assert len(sanitize('<a href="x">1</a><a href="x">2</a>').problems) == 1


@pytest.mark.parametrize(
    "href",
    [
        "https://shop.example.test@evil.test/it/x/",
        "https://shop.example.test:8443/it/x/",
        "https://shop.example.test./it/x/",
    ],
)
def test_look_alike_hosts_stay_external(settings, href):
    settings.SITE_URL = "https://shop.example.test"
    out = sanitize(f'<a href="{href}">x</a>').html
    assert out == f'<p><a href="{href}" rel="noopener noreferrer">x</a></p>\n'


@pytest.mark.parametrize(
    "href",
    ["/it/\\x", "/it/%2e%2e/", "mailto:a%0d%0abcc@b.test", "/it/a\u2028b", "/it/a\u00a0b"],
)
def test_more_links_removed(href):
    assert sanitize(f'<a href="{href}">x</a>').html == "<p>x</p>\n"


def test_tokens_in_alt_and_quotes_in_the_shop_email():
    values = live_fields.values_for(ShopSettings(email='a"onclick="x@b.test'), "it")
    clean = sanitize(f'<p>[email] <img src="{IMG}" alt="[email]"></p>', images=IMAGES).html
    out = str(live_fields.render(clean, values))
    assert 'alt="[email]"' in out

    attrs: list[tuple[str, list[str]]] = []

    class Tags(HTMLParser):
        def handle_starttag(self, tag, found):
            attrs.append((tag, [name for name, _ in found]))

    Tags().feed(out)
    assert ("a", ["href"]) in attrs


@pytest.mark.parametrize(
    "raw",
    [
        "<svg>" * 20000 + "</b>" * 25000,
        "<form>" * 16000 + "</p>" * 25000,
        "<div>" * 20000 + "</b>" * 25000,
        "<p><b><i>" * 9000 + "</ul>" * 20000,
        "<ul><li>" * 25000,
        "<script>" + "</b>" * 49000,
        "<" * 200_000,
        "</" * 100_000,
        "&" * 200_000,
    ],
    ids=["svg", "form", "div", "inline", "lists", "script", "lt", "close", "amp"],
)
def test_hostile_input_is_fast(raw):
    started = time.perf_counter()
    sanitize(raw)
    assert time.perf_counter() - started < 1


def test_too_many_dropped_elements_drop_the_rest():
    deep = page_html.MAX_DEPTH + 1
    assert sanitize("<p>a</p>" + "<svg>" * deep + "</svg>" * deep + "<p>b</p>").html == "<p>a</p>\n"
    deep -= 1
    assert sanitize("<svg>" * deep + "</svg>" * deep + "<p>b</p>").html == "<p>b</p>\n"


def test_a_parsed_document_sanitises_like_the_text():
    raw = f'<p>a<img src="{IMG}"></p>'
    document = parse(raw)
    assert document.image_srcs == (IMG,)
    assert sanitize(document, images=IMAGES) == sanitize(raw, images=IMAGES)


@pytest.mark.django_db
def test_clean_input_parses_each_body_once(monkeypatch):
    calls: list[str] = []
    real = page_html._parse
    monkeypatch.setattr(page_html, "_parse", lambda raw: calls.append(raw) or real(raw))
    data = pages.PageInput(body_it="<p>uno</p>", body_en="<p>due</p>")
    cleaned = pages.clean_input(data, kind="custom", key="")
    assert calls == ["<p>uno</p>", "<p>due</p>"]
    assert cleaned.content.body_en == "<p>due</p>\n"
