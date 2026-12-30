"""Allowlist rebuilder for owner-written page HTML (plan-009 slice B, §3 and amendment F9).

Never a pass-through: the input is parsed, turned into blocks and inline runs, and written again
with only the elements and attributes named here; every text and attribute value is escaped by
this module. Anything unknown is unwrapped (its text is kept) or dropped with its content, and an
unclosed raw-text element drops the rest of the input.
"""

import html
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from html.parser import HTMLParser
from itertools import groupby
from typing import NamedTuple
from urllib.parse import urlsplit

from django.conf import settings

from .banner_rules import is_safe_path


class Profile(StrEnum):
    FULL = "full"  # page bodies
    MINI = "mini"  # FAQ answers: no headings, quotes or images


FULL = Profile.FULL
MINI = Profile.MINI

PAGE_IMAGE_RE = re.compile(r"^/media/pages/[0-9a-f]{32}\.webp$")
MAX_URL = 500
MAX_ALT = 200
MAX_DEPTH = 60  # deeper elements are unwrapped, so the walk below can recurse safely
MAX_LIST_DEPTH = 3

# fmt: off
_DROP = frozenset({
    "script", "style", "template", "iframe", "object", "embed", "noscript", "svg", "math", "head",
    "title", "xml", "meta", "link", "form", "input", "button", "select", "textarea", "xmp",
    "noembed", "noframes",
})
# never have content: they must not open drop-with-content mode (F9a)
_VOID = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "keygen", "link", "meta", "param",
    "source", "track", "wbr",
})
# a self-closed `<script/>` still opens the element in a browser
_RAW_TEXT = frozenset({
    "script", "style", "textarea", "title", "xmp", "iframe", "noembed", "noframes", "noscript",
    "template",
})
# unwrapped, but they still separate paragraphs
_BREAKS = frozenset({
    "address", "article", "aside", "body", "caption", "center", "dd", "div", "dl", "dt",
    "figcaption", "figure", "footer", "header", "hr", "li", "main", "nav", "p", "pre", "section",
    "table", "tbody", "td", "tfoot", "th", "thead", "tr",
})
# fmt: on
_HEADINGS = {"h1": "h2", "h2": "h2", "h3": "h3", "h4": "h3", "h5": "h3", "h6": "h3"}
_CLOSES_P = _BREAKS | _HEADINGS.keys() | {"ul", "ol", "blockquote"}
_INLINE = frozenset({"a", "b", "strong", "i", "em", "u", "span", "font", "o:p"})

_WS = re.compile(r"[ \t\n\r\f]+")  # not str.split(): a no-break space is kept
_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f\ud800-\udfff]")
_UNPARSEABLE = re.compile(r"[\x00\ud800-\udfff]")
_OPEN_MARKUP = re.compile(r"<[a-zA-Z!/?]")
_URL_STRIP = "".join(map(chr, range(33)))
_SCHEME = re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*):")
_EMAIL = re.compile(r"[A-Za-z0-9._+\-]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)+")
_PHONE = re.compile(r"[0-9 +()\-]{1,40}")
_SIZE = re.compile(r"[1-9][0-9]{0,4}")


@dataclass(frozen=True)
class Cleaned:
    html: str  # canonical: one block per line, "" when there is nothing
    # owner-facing; not compared, so sanitising the output again gives an equal result
    problems: tuple[str, ...] = field(compare=False)
    image_urls: tuple[str, ...]


# --- parse ------------------------------------------------------------------------------------
@dataclass
class _El:
    tag: str
    attrs: dict[str, str]
    children: list["_El | str"] = field(default_factory=list)


class _TreeParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _El("", {})
        self._open: list[_El] = [self.root]
        self._dropped: list[str] = []  # open drop-with-content elements
        self._stopped = False  # too many of them: the rest of the input is dropped

    def _drop(self, tag: str) -> None:
        # bounded, so that looking for the element an end tag closes stays cheap
        if len(self._dropped) < MAX_DEPTH:
            self._dropped.append(tag)
        else:
            self._stopped = True  # fail closed, as for an unclosed raw-text element

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._stopped:
            return
        if self._dropped:
            if tag == "body" and self._dropped[0] == "head":
                self._dropped.clear()  # a browser ends <head> here, closed or not
            elif tag not in _VOID and (tag in _DROP or tag == self._dropped[0]):
                self._drop(tag)
            return
        values: dict[str, str] = {}
        for name, value in attrs:
            values.setdefault(name, value or "")  # the first one wins, as in a browser
        if tag == "span" and "mso-list:ignore" in _WS.sub("", values.get("style", "")).lower():
            self._drop(tag)  # the bullet Word writes as text
            return
        if tag in _DROP:
            if tag not in _VOID:
                self._drop(tag)
            return
        if tag in _VOID:
            if tag in ("br", "img", "hr"):
                self._open[-1].children.append(_El(tag, values))
            return
        self._auto_close(tag)
        if len(self._open) > MAX_DEPTH:
            return
        element = _El(tag, values)
        self._open[-1].children.append(element)
        self._open.append(element)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _RAW_TEXT:
            self.handle_starttag(tag, attrs)
        elif not self._dropped and tag not in _DROP:
            self.handle_starttag(tag, attrs)
            if tag not in _VOID:
                self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if self._stopped:
            return
        stack = self._dropped if self._dropped else [el.tag for el in self._open]
        for at in range(len(stack) - 1, -1, -1):
            if stack[at] == tag:
                del (self._dropped if self._dropped else self._open)[at:]
                return

    def handle_data(self, data: str) -> None:
        if not self._dropped:
            self._open[-1].children.append(_CONTROLS.sub("", data))

    def _auto_close(self, tag: str) -> None:
        """`<p>a<p>b` and `<li>a<li>b`: the second one ends the first."""
        if tag in _CLOSES_P:
            for at in range(len(self._open) - 1, 0, -1):
                if self._open[at].tag == "p":
                    del self._open[at:]
                    break
                if self._open[at].tag not in _INLINE:
                    break
        if tag == "li":
            for at in range(len(self._open) - 1, 0, -1):
                if self._open[at].tag in ("ul", "ol"):
                    break
                if self._open[at].tag == "li":
                    del self._open[at:]
                    break


def _parse(raw: str) -> _El:
    parser = _TreeParser()
    try:
        parser.feed(_UNPARSEABLE.sub("", raw))
        # an unfinished tag or comment at the end is dropped, not shown as text
        if not _OPEN_MARKUP.match(parser.rawdata):
            parser.close()
    except (AssertionError, ValueError):  # html.parser on broken `<![` markup: keep what we have
        pass
    _join_text(parser.root)
    return parser.root


def _join_text(el: _El) -> None:
    """Adjacent text pieces become one: html.parser hands over each stray `<` on its own, and
    200 000 one-character pieces made every later step slow. Same text, so the same output."""
    children: list[_El | str] = []
    run: list[str] = []
    for child in el.children:
        if isinstance(child, str):
            run.append(child)
            continue
        if run:
            children.append("".join(run))
            run = []
        _join_text(child)  # depth is bounded by MAX_DEPTH
        children.append(child)
    if run:
        children.append("".join(run))
    el.children = children


# --- URLs -------------------------------------------------------------------------------------
def _url_value(value: str) -> str:
    """What a browser would read: no tab / LF / CR, no leading or trailing control or space."""
    return value.replace("\t", "").replace("\n", "").replace("\r", "").strip(_URL_STRIP)


def _clean_href(raw: str) -> str | None:
    """The href to write, or None when the link is not allowed (F9b)."""
    value = _url_value(raw)
    match = _SCHEME.match(value)
    if match is None:
        return value if is_safe_path(value) else None
    scheme = match[1].lower()
    rest = value[match.end() :]
    if scheme == "mailto":
        return f"mailto:{rest}" if len(value) <= MAX_URL and _EMAIL.fullmatch(rest) else None
    if scheme == "tel":
        ok = _PHONE.fullmatch(rest) and any(c.isdigit() for c in rest)
        return f"tel:{rest}" if ok else None
    if scheme not in ("http", "https") or not rest.startswith("//") or len(value) > MAX_URL:
        return None
    if "\\" in value or any(c.isspace() or not c.isprintable() for c in value):
        return None
    try:
        parts = urlsplit(value)
        host = parts.hostname
    except ValueError:
        return None
    if not host:
        return None
    if parts.netloc.lower() == urlsplit(settings.SITE_URL).netloc.lower():
        path = value[match.end() + 2 + len(parts.netloc) :]
        if is_safe_path(path):
            return path
    return f"https:{rest}" if scheme == "https" else None


# --- blocks and inline runs -------------------------------------------------------------------
class _Marks(NamedTuple):
    href: str | None = None
    strong: bool = False
    em: bool = False


class _Image(NamedTuple):
    src: str
    alt: str
    width: int
    height: int


class _Atom(NamedTuple):
    kind: str  # "text" | "br" | "soft" (a break between blocks inside a list item) | "img"
    marks: _Marks = _Marks()
    text: str = ""
    image: _Image | None = None


@dataclass
class _Para:
    tag: str
    atoms: list[_Atom]


@dataclass
class _List:
    tag: str
    items: list[list["_Atom | _List"]] = field(default_factory=list)
    word: bool = False  # built from Word list paragraphs: the next one joins it


@dataclass
class _Quote:
    blocks: list["_Block"]


_Block = _Para | _List | _Quote


@dataclass
class _Flow:
    """Where top-level (or quoted) content goes: a run of blocks."""

    quote: bool = False
    tag: str = "p"
    blocks: list[_Block] = field(default_factory=list)
    atoms: list[_Atom] = field(default_factory=list)

    def add(self, atom: _Atom) -> None:
        self.atoms.append(atom)

    def flush(self) -> None:
        if _has_content(self.atoms):
            self.blocks.append(_Para(self.tag, self.atoms))
        self.atoms = []


@dataclass
class _Item:
    """One list item: inline content and nested lists only."""

    depth: int
    parts: list[_Atom | _List] = field(default_factory=list)
    after: list[list[_Atom | _List]] = field(default_factory=list)  # items nested too deep

    def add(self, atom: _Atom) -> None:
        self.parts.append(atom)


def _has_content(atoms: Sequence[_Atom]) -> bool:
    return any(a.kind == "img" or (a.kind == "text" and a.text.strip()) for a in atoms)


def _is_word_list(el: _El) -> bool:
    style = _WS.sub("", el.attrs.get("style", "")).lower()
    return "MsoListParagraph" in el.attrs.get("class", "") or "mso-list:l" in style


class _Builder:
    def __init__(self, profile: Profile, images: Mapping[str, tuple[int, int]] | None) -> None:
        self.profile = profile
        self.images = images
        self.problems: dict[str, None] = {}  # ordered, unique

    def walk(self, nodes: list[_El | str], sink: _Flow | _Item, marks: _Marks) -> None:
        for node in nodes:
            if isinstance(node, str):
                sink.add(_Atom("text", marks, node))
            else:
                self.element(node, sink, marks)

    def element(self, el: _El, sink: _Flow | _Item, marks: _Marks) -> None:
        tag = el.tag
        if tag == "br":
            sink.add(_Atom("br", marks))
        elif tag == "img":
            image = self.image(el)
            if image:
                sink.add(_Atom("img", marks, image=image))
        elif tag == "a":
            href = self.href(el)
            if href and marks.href is None:
                marks = marks._replace(href=href)
            self.walk(el.children, sink, marks)
        elif tag in ("strong", "b"):
            # Google Docs wraps a whole paste in <b style="font-weight:normal">
            if "font-weight:normal" not in _WS.sub("", el.attrs.get("style", "")).lower():
                marks = marks._replace(strong=True)
            self.walk(el.children, sink, marks)
        elif tag in ("em", "i"):
            self.walk(el.children, sink, marks._replace(em=True))
        elif tag in ("ul", "ol"):
            self.list_element(el, sink, marks)
        elif tag == "blockquote" and self.profile is FULL and isinstance(sink, _Flow):
            if sink.quote:
                self.block("p", el, sink, marks)
                return
            sink.flush()
            inner = _Flow(quote=True)
            self.walk(el.children, inner, marks)
            inner.flush()
            sink.blocks.append(_Quote(inner.blocks))
        elif tag in _HEADINGS:
            self.block(_HEADINGS[tag] if self.profile is FULL else "p", el, sink, marks)
        elif tag == "p" and isinstance(sink, _Flow) and _is_word_list(el):
            self.word_item(el, sink, marks)
        elif tag in _BREAKS or tag == "blockquote":
            self.block("p", el, sink, marks)
        else:
            self.walk(el.children, sink, marks)

    def block(self, tag: str, el: _El, sink: _Flow | _Item, marks: _Marks) -> None:
        if isinstance(sink, _Item):
            sink.add(_Atom("soft"))
            self.walk(el.children, sink, marks)
            sink.add(_Atom("soft"))
            return
        sink.flush()
        outer, sink.tag = sink.tag, tag
        self.walk(el.children, sink, marks)
        sink.flush()
        sink.tag = outer

    def list_element(self, el: _El, sink: _Flow | _Item, marks: _Marks) -> None:
        new = _List(el.tag)
        if isinstance(sink, _Flow):
            sink.flush()
            self.list_items(el, new, 1, marks, sink)
            sink.blocks.append(new)
        elif sink.depth < MAX_LIST_DEPTH:
            self.list_items(el, new, sink.depth + 1, marks, sink)
            sink.parts.append(new)
        else:  # too deep: its items follow the current one
            self.list_items(el, new, sink.depth, marks, sink)
            sink.after.extend(new.items)

    def list_items(
        self, el: _El, target: _List, depth: int, marks: _Marks, parent: _Flow | _Item
    ) -> None:
        for child in el.children:
            if isinstance(child, str) and not _WS.sub("", child):
                continue
            if isinstance(child, _El) and child.tag in ("ul", "ol"):
                # a list directly inside a list (what execCommand "indent" writes)
                if target.items and depth < MAX_LIST_DEPTH:
                    nested = _List(child.tag)
                    self.list_items(child, nested, depth + 1, marks, parent)
                    target.items[-1].append(nested)
                else:
                    self.list_items(child, target, depth, marks, parent)
                continue
            item = _Item(depth)
            if isinstance(child, _El) and child.tag == "li":
                self.walk(child.children, item, marks)
            else:
                self.walk([child], item, marks)
            target.items.append(item.parts)
            target.items.extend(item.after)

    def word_item(self, el: _El, sink: _Flow, marks: _Marks) -> None:
        sink.flush()
        item = _Item(1)
        self.walk(el.children, item, marks)
        last = sink.blocks[-1] if sink.blocks else None
        if not (isinstance(last, _List) and last.word):
            last = _List("ul", word=True)
            sink.blocks.append(last)
        last.items.append(item.parts)
        last.items.extend(item.after)

    def href(self, el: _El) -> str | None:
        raw = el.attrs.get("href", "")
        if not raw:
            return None
        href = _clean_href(raw)
        if href is None:
            shown = _CONTROLS.sub("", _url_value(raw))
            shown = shown if len(shown) <= 60 else f"{shown[:60]}…"
            self.problems[f"A link to '{shown}' was removed."] = None
        return href

    def image(self, el: _El) -> _Image | None:
        src = _url_value(el.attrs.get("src", ""))
        if self.profile is MINI:
            self.problems["A picture was removed: answers cannot hold pictures."] = None
            return None
        size: tuple[int, int] | None = None
        if PAGE_IMAGE_RE.fullmatch(src):
            if self.images is not None:
                size = self.images.get(src)
            else:
                w, h = el.attrs.get("width", ""), el.attrs.get("height", "")
                if _SIZE.fullmatch(w) and _SIZE.fullmatch(h):
                    size = (int(w), int(h))
        if size is None:
            self.problems["A picture was removed: only pictures uploaded here can be used."] = None
            return None
        alt = _WS.sub(" ", _CONTROLS.sub("", el.attrs.get("alt", ""))).strip(" ")
        return _Image(src, alt[:MAX_ALT].rstrip(" "), *size)


# --- tidy -------------------------------------------------------------------------------------
def _trim_end(out: list[_Atom]) -> None:
    while out and out[-1].kind == "text":
        text = out[-1].text.rstrip(" ")
        if text:
            out[-1] = out[-1]._replace(text=text)
            return
        out.pop()


def _tidy_inline(atoms: Sequence[_Atom]) -> list[_Atom]:
    """Collapsed white space, at most two <br> in a row, none at either end."""
    out: list[_Atom] = []
    soft = False
    for atom in atoms:
        if atom.kind == "soft":
            soft = True
            continue
        if atom.kind == "text":
            atom = atom._replace(text=_WS.sub(" ", atom.text))
            if not atom.text or (soft and atom.text == " "):
                continue
        if soft:
            _trim_end(out)
            if out and out[-1].kind != "br" and atom.kind != "br":
                out.append(_Atom("br"))
            soft = False
        if atom.kind == "text":
            after_gap = not out or out[-1].kind == "br"
            if after_gap or (out[-1].kind == "text" and out[-1].text.endswith(" ")):
                atom = atom._replace(text=atom.text.lstrip(" "))
                if not atom.text:
                    continue
        elif atom.kind == "br":
            _trim_end(out)
            if not out or [a.kind for a in out[-2:]] == ["br", "br"]:
                continue
        out.append(atom)
    while True:
        _trim_end(out)
        if not out or out[-1].kind != "br":
            return out
        out.pop()


def _tidy_item(parts: Sequence[_Atom | _List]) -> list[_Atom | _List]:
    out: list[_Atom | _List] = []
    run: list[_Atom] = []

    def flush() -> None:
        atoms = _tidy_inline(run)
        if _has_content(atoms):
            out.extend(atoms)
        run.clear()

    for part in parts:
        if isinstance(part, _Atom):
            run.append(part)
            continue
        nested = _tidy_block(part)
        if isinstance(nested, _List):  # an emptied list leaves the text around it as one run
            flush()
            out.append(nested)
    flush()
    return out


def _tidy_block(block: _Block) -> _Block | None:
    if isinstance(block, _Para):
        atoms = _tidy_inline(block.atoms)
        return _Para(block.tag, atoms) if _has_content(atoms) else None
    if isinstance(block, _List):
        items = [kept for item in block.items if (kept := _tidy_item(item))]
        return _List(block.tag, items) if items else None
    blocks = [tidy for b in block.blocks if (tidy := _tidy_block(b))]
    return _Quote(blocks) if blocks else None


# --- write ------------------------------------------------------------------------------------
def _attr(value: str) -> str:
    return html.escape(value, quote=True)


def _inline_html(atoms: Sequence[_Atom], image_urls: dict[str, None]) -> str:
    def leaf(atom: _Atom) -> str:
        if atom.kind == "br":
            return "<br>"
        if atom.image is None:
            return html.escape(atom.text, quote=False)
        image_urls[atom.image.src] = None
        return (
            f'<img src="{_attr(atom.image.src)}" alt="{_attr(atom.image.alt)}" '
            f'width="{atom.image.width}" height="{atom.image.height}" '
            'loading="lazy" decoding="async">'
        )

    out: list[str] = []
    for href, linked in groupby(atoms, key=lambda a: a.marks.href):
        inner: list[str] = []
        for strong, bolded in groupby(linked, key=lambda a: a.marks.strong):
            text = ""
            for em, run in groupby(bolded, key=lambda a: a.marks.em):
                chunk = "".join(leaf(a) for a in run)
                text += f"<em>{chunk}</em>" if em else chunk
            inner.append(f"<strong>{text}</strong>" if strong else text)
        content = "".join(inner)
        if href is None:
            out.append(content)
        else:
            rel = ' rel="noopener noreferrer"' if href.startswith("https:") else ""
            out.append(f'<a href="{_attr(href)}"{rel}>{content}</a>')
    return "".join(out)


def _block_html(block: _Block, image_urls: dict[str, None]) -> str:
    if isinstance(block, _Para):
        return f"<{block.tag}>{_inline_html(block.atoms, image_urls)}</{block.tag}>"
    if isinstance(block, _Quote):
        inner = "".join(_block_html(b, image_urls) for b in block.blocks)
        return f"<blockquote>{inner}</blockquote>"
    items = []
    for item in block.items:
        content = ""
        for is_text, run in groupby(item, key=lambda p: isinstance(p, _Atom)):
            if is_text:
                content += _inline_html([p for p in run if isinstance(p, _Atom)], image_urls)
            else:
                content += "".join(_block_html(p, image_urls) for p in run if isinstance(p, _List))
        items.append(f"<li>{content}</li>\n")
    return f"<{block.tag}>\n{''.join(items)}</{block.tag}>"


# --- public -----------------------------------------------------------------------------------
@dataclass(frozen=True)
class Document:
    """Parsed input: parse once, then look up its pictures and `sanitize` it."""

    root: _El

    @property
    def image_srcs(self) -> tuple[str, ...]:
        """The page-picture srcs found, to look up in the database before `sanitize`."""
        found: dict[str, None] = {}

        def visit(el: _El) -> None:
            if el.tag == "img":
                src = _url_value(el.attrs.get("src", ""))
                if PAGE_IMAGE_RE.fullmatch(src):
                    found[src] = None
            for child in el.children:
                if isinstance(child, _El):
                    visit(child)

        visit(self.root)
        return tuple(found)


def parse(raw: str) -> Document:
    return Document(_parse(raw))


def sanitize(
    raw: str | Document,
    *,
    profile: Profile = FULL,
    images: Mapping[str, tuple[int, int]] | None = None,
) -> Cleaned:
    """The canonical safe form of `raw`.

    `images` = {url: (width, height)} of the stored pictures (save and preview): an <img> is kept
    only when its src is in it. `images=None` (render time) keeps a pattern-valid <img> with its
    own width and height."""
    builder = _Builder(profile, images)
    flow = _Flow()
    document = raw if isinstance(raw, Document) else parse(raw)
    builder.walk(document.root.children, flow, _Marks())
    flow.flush()
    image_urls: dict[str, None] = {}
    lines = [_block_html(t, image_urls) for b in flow.blocks if (t := _tidy_block(b))]
    return Cleaned(
        html="".join(f"{line}\n" for line in lines),
        problems=tuple(builder.problems),
        image_urls=tuple(image_urls),
    )


def image_srcs(raw: str) -> tuple[str, ...]:
    """The page-picture srcs found in `raw`."""
    return parse(raw).image_srcs


_BLOCK_TAG = re.compile(r"</?(?:p|h2|h3|ul|ol|li|blockquote|br)\b[^>]*>")
_ANY_TAG = re.compile(r"<[^>]*>")


def text_of(html_text: str) -> str:
    """The plain text of sanitised HTML, white space collapsed."""
    text = _ANY_TAG.sub("", _BLOCK_TAG.sub(" ", html_text))
    return " ".join(html.unescape(text).split())


def is_empty(html_text: str) -> bool:
    """No text and no picture (sanitised HTML)."""
    return not text_of(html_text) and "<img " not in html_text
