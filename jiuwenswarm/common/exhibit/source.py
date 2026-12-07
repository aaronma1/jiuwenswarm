"""Exhibit page source: stamping elements and applying the viewer's edit operations to the stored page.

The viewer edits a page by id, not by DOM. Every element of the stored HTML that can be edited gets an ordinal (the
number of its start tag, counted from 1 by one tokenizer, `scan`), the page is shown with that number written on the
element as `data-ex-id` (`stamp`), and the edit script reports operations by number. `apply_ops` then changes the stored
text by span, so every byte outside the touched spans stays as it was and the agent's own {old, new} edits keep
working. Stamping and applying use the same `scan`, so a number means the same element in both.

The scan follows the browser's tree building closely enough to know where an element's source span matches the
element the browser builds (implied end tags, misnested formatting, tables). Where it can't be sure, it leaves the
element unstamped: an unstamped element can't be edited, but nothing is edited wrongly.

The operations come from a script running in the page's frame, so they are untrusted: every field is checked here.
Standard library only: no openjiuwen imports, no storage (see `exhibits.save_user_edit`).
"""

from __future__ import annotations

import bisect
import hashlib
import html as html_lib
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any

MAX_OPS = 50
MAX_IDS = 200
MAX_TEXT_HTML_CHARS = 100_000
MAX_INSERT_CHARS = 10_000
STAMP_ID = "data-ex-id"
STAMP_TEXT = "data-ex-text"
STRUCTURAL_OPS = frozenset({"move", "duplicate", "paste", "insert", "delete"})
# "section": an <h2> (text) followed by a <p> (body); "slide": the same inside a <section class="ex-slide"> (a new slide
# of a Slides exhibit)
INSERT_TAGS = ("h2", "h3", "p", "section", "slide")

# What the style operation may set, with the values each accepts. Values never contain a quote, a semicolon, a
# bracket, a backslash or url(, so a value can't end its declaration, its attribute or load anything.
_LENGTH = r"(?:0|-?(?:\d{1,5}|\d{0,5}\.\d{1,4})(?:px|%|em|rem|vw|vh|pt|ch))"
_POSITIVE = r"(?:0|(?:\d{1,5}|\d{0,5}\.\d{1,4})(?:px|%|em|rem|vw|vh|pt|ch))"
_COLOR_FUNCTION = r"(?:rgb|rgba|hsl|hsla)\(\s*[0-9.\s,%/-]{1,48}\)"
_STYLE_VALUES: dict[str, re.Pattern[str]] = {
    "translate": re.compile(rf"^{_LENGTH}(?: {_LENGTH})?$"),
    "width": re.compile(rf"^(?:auto|{_POSITIVE})$"),
    "height": re.compile(rf"^(?:auto|{_POSITIVE})$"),
    "font-weight": re.compile(r"^(?:normal|bold|bolder|lighter|[1-9]00)$"),
    "font-style": re.compile(r"^(?:normal|italic|oblique)$"),
    "font-size": re.compile(
        rf"^(?:{_POSITIVE}|xx-small|x-small|small|medium|large|x-large|xx-large|smaller|larger)$"),
    "color": re.compile(
        rf"^(?:#(?:[0-9a-fA-F]{{3,4}}|[0-9a-fA-F]{{6}}|[0-9a-fA-F]{{8}})|[a-zA-Z]{{3,30}}|{_COLOR_FUNCTION}"
        r"|var\(--[A-Za-z0-9_-]{1,40}\))$"),
    "text-align": re.compile(r"^(?:left|right|center|justify|start|end)$"),
    "text-decoration": re.compile(
        r"^(?:none|(?:underline|line-through|overline)(?: (?:underline|line-through|overline)){0,2})$"),
}
STYLE_PROPERTIES = tuple(_STYLE_VALUES)
_INLINE_STYLE_PROPERTIES = ("color", "font-weight", "font-style", "font-size", "text-decoration")

_CLASS_RE = re.compile(r"^[\w -]{1,200}$")
_HREF_RE = re.compile(r"^(?:(?:https?://|mailto:)[^\s<>\"'`\\\x00-\x1f]{1,2000}|#[A-Za-z0-9_:.-]{1,200})$", re.I)

_INLINE_TAGS = frozenset({"b", "i", "u", "strong", "em", "s", "sub", "sup", "br", "code", "span", "a"})
# Content of these is dropped, not just their tags, when a text edit carries them.
_DROP_CONTENT = frozenset({"script", "style", "iframe", "object", "embed", "template", "noscript", "textarea",
                           "title", "svg", "math", "select", "option", "head"})

# ---------------------------------------------------------------- the scan: HTML tree building, as far as needed

_VOID = frozenset("area base basefont bgsound br col embed frame hr img input keygen link meta param source track "
                  "wbr".split())
_FORMATTING = frozenset("a b big code em font i nobr s small strike strong tt u".split())
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_SPECIAL = frozenset(
    "address applet area article aside base basefont bgsound blockquote body br button caption center col colgroup "
    "dd details dir div dl dt embed fieldset figcaption figure footer form frame frameset h1 h2 h3 h4 h5 h6 head "
    "header hgroup hr html iframe img input keygen li link listing main marquee menu meta nav noembed noframes "
    "noscript object ol p param plaintext pre script search section select source style summary table tbody td "
    "template textarea tfoot th thead title tr track ul wbr xmp".split())
_DEFAULT_SCOPE = frozenset({"applet", "caption", "html", "table", "td", "th", "marquee", "object", "template"})
_BUTTON_SCOPE = _DEFAULT_SCOPE | {"button"}
_LIST_SCOPE = _DEFAULT_SCOPE | {"ol", "ul"}
_TABLE_SCOPE = frozenset({"html", "table", "template"})
_P_CLOSERS = frozenset(
    "address article aside blockquote center details dialog dir div dl fieldset figcaption figure footer form "
    "h1 h2 h3 h4 h5 h6 header hgroup hr li listing main menu nav ol p pre search section summary table ul dd dt "
    "xmp plaintext".split())
_BLOCK_END = frozenset(
    "address article aside blockquote button center details dialog dir div dl fieldset figcaption figure footer form "
    "header hgroup listing main menu nav ol pre search section summary ul".split())
_TABLE_PARTS = frozenset({"table", "thead", "tbody", "tfoot", "tr", "td", "th", "caption", "colgroup"})
_TABLE_ROWS = frozenset({"table", "thead", "tbody", "tfoot", "tr"})
_TABLE_OK = _TABLE_PARTS | {"script", "style", "template", "form", "input"}

# Never stamped: structure the viewer shouldn't offer, and elements with no box of their own.
_NEVER_STAMPED = frozenset(
    "html head body script style template noscript textarea title link meta base option optgroup col colgroup area "
    "param source track wbr".split())
# Stamped as one unit: nothing inside them is.
_UNITS = frozenset({"head", "template", "noscript", "textarea", "title", "select", "svg", "math", "object", "video",
                    "audio", "canvas", "iframe", "button", "script", "style"})
# Never edited as text, even when their content looks like inline markup.
_NO_TEXT = frozenset({"pre", "textarea", "script", "style", "button", "select", "option", "svg", "math", "object",
                      "iframe", "canvas", "video", "audio", "table", "head", "html", "body"})

_NAME_RE = re.compile(r"[A-Za-z][^\s/>]*")
_ATTR_RE = re.compile(r"""([^\s"'<>/=]+)(?:(\s*=\s*)(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?""")
_VISIBLE_STRIP_RE = re.compile(r"<[^>]*>|&nbsp;|&#0*160;|&#x0*a0;", re.I)


class SourceError(ValueError):
    """A refused edit: an error code (invalid_input, unreadable) and a message saying what was wrong."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _invalid(message: str) -> SourceError:
    return SourceError("invalid_input", message)


@dataclass
class Element:
    """One element of the page, from its start tag.

    Attributes:
        ordinal: The number of its start tag, from 1, over every start tag of the page.
        tag: The lower-case tag name.
        start: Offset of its start tag.
        start_end: Offset just after its start tag.
        end_start: Offset of its end tag; None for a void or self-closing element.
        end: Offset just after the element (its end tag, or its start tag when it has none).
        n_starts: How many start tags the element holds, itself included.
        parent: Ordinal of the element it was found in, or None at the top.
        matched: It has an explicit end tag, or is void or self-closing.
        stampable: The viewer may select and change it.
        text_ok: Its content is only text and allowlisted inline markup, so it may be edited as text.
    """

    ordinal: int
    tag: str
    start: int
    start_end: int
    end_start: int | None
    end: int
    n_starts: int
    parent: int | None
    matched: bool = False
    bad: bool = False
    blocked: bool = False
    stampable: bool = False
    text_ok: bool = False


class _Open:
    """An element on the scanner's stack of open elements."""

    __slots__ = ("ordinal", "tag", "bad", "text_ok")

    def __init__(self, ordinal: int, tag: str, bad: bool) -> None:
        self.ordinal, self.tag, self.bad, self.text_ok = ordinal, tag, bad, True


class _Scanner(HTMLParser):
    """Walks a page once, keeping the stack of open elements the way a browser would."""

    def __init__(self, page: str) -> None:
        super().__init__(convert_charrefs=False)
        self.page = page
        self.lines = [0] + [m.end() for m in re.finditer("\n", page)]
        self.stack: list[_Open] = []
        self.elements: list[Element] = []

    # --- positions

    def _offset(self) -> int:
        line, col = self.getpos()
        return self.lines[line - 1] + col

    # --- the stack

    def _foreign(self) -> bool:
        return any(entry.tag in ("svg", "math") for entry in self.stack)

    def _find(self, tags: str | frozenset[str], stop: frozenset[str]) -> int | None:
        wanted = {tags} if isinstance(tags, str) else tags
        for i in range(len(self.stack) - 1, -1, -1):
            tag = self.stack[i].tag
            if tag in wanted:
                return i
            if tag in stop:
                return None
        return None

    def _find_lowest(self, candidates: frozenset[str], stop: frozenset[str]) -> int | None:
        lowest = None
        for i in range(len(self.stack) - 1, -1, -1):
            tag = self.stack[i].tag
            if tag in stop:
                break
            if tag in candidates:
                lowest = i
        return lowest

    def _finalize(self, entry: _Open, end_start: int | None = None, end: int | None = None) -> None:
        element = self.elements[entry.ordinal - 1]
        element.n_starts = len(self.elements) - entry.ordinal + 1
        element.bad = entry.bad
        element.text_ok = entry.text_ok
        if end_start is not None and end is not None and not entry.bad:
            element.matched, element.end_start, element.end = True, end_start, end

    def _pop_to(self, index: int, end_start: int | None = None, end: int | None = None) -> None:
        """Close the open element at index and everything above it; only that one has the end tag, if any."""
        while len(self.stack) - 1 > index:
            self._finalize(self.stack.pop())
        self._finalize(self.stack.pop(), end_start, end)

    # --- start tags

    def _implied_end_tags(self, tag: str) -> None:
        """Close what a start tag closes by itself (the optional end tags)."""
        stack = self.stack
        if tag in _P_CLOSERS:
            index = self._find("p", _BUTTON_SCOPE)
            if index is not None:
                self._pop_to(index)
        if tag in _HEADINGS and stack and stack[-1].tag in _HEADINGS:
            self._pop_to(len(stack) - 1)
        if tag in ("li", "dd", "dt"):
            wanted = {"li"} if tag == "li" else {"dd", "dt"}
            for i in range(len(stack) - 1, -1, -1):
                if stack[i].tag in wanted:
                    self._pop_to(i)
                    break
                if stack[i].tag in _SPECIAL and stack[i].tag not in ("address", "div", "p"):
                    break
        elif tag in ("option", "optgroup"):
            if stack and stack[-1].tag == "option":
                self._pop_to(len(stack) - 1)
            if tag == "optgroup" and stack and stack[-1].tag == "optgroup":
                self._pop_to(len(stack) - 1)
        elif tag == "button":
            index = self._find("button", _DEFAULT_SCOPE)
            if index is not None:
                self._pop_to(index)
        elif tag == "a":
            index = self._find("a", _DEFAULT_SCOPE | {"button"})
            if index is not None:  # a link inside a link: the browser rebuilds both, so neither is trusted
                stack[index].bad = True
                self._finalize(stack.pop(index))
        elif tag in _TABLE_PARTS:
            self._implied_table_ends(tag)

    def _implied_table_ends(self, tag: str) -> None:
        if tag in ("td", "th"):
            index = self._find_lowest(frozenset({"td", "th"}), frozenset({"tr", "table", "template", "html"}))
        elif tag == "tr":
            index = self._find_lowest(frozenset({"tr", "td", "th"}), _TABLE_SCOPE)
        elif tag in ("thead", "tbody", "tfoot"):
            index = self._find_lowest(frozenset({"thead", "tbody", "tfoot", "tr", "td", "th"}), _TABLE_SCOPE)
        elif tag in ("caption", "colgroup"):
            index = self._find_lowest(
                frozenset({"caption", "colgroup", "thead", "tbody", "tfoot", "tr", "td", "th"}), _TABLE_SCOPE)
        else:
            index = None
        if index is not None:
            self._pop_to(index)

    def _start(self, tag: str, attrs: list[tuple[str, str | None]], self_closing: bool) -> None:
        page = self.page
        start = self._offset()
        raw = self.get_starttag_text() or ""
        if not raw or not page.startswith(raw, start):
            raise SourceError("unreadable", "The page could not be read: a tag was not where the parser said.")
        foreign = self._foreign()
        if not foreign:
            self._implied_end_tags(tag)
            if self.stack and self.stack[-1].tag in _TABLE_ROWS and tag not in _TABLE_OK:
                # The browser moves this element out in front of the table, so the table's span isn't its content.
                index = self._find("table", frozenset())
                for entry in self.stack[index or 0:]:
                    entry.bad = True
        inline = tag in _INLINE_TAGS and _inline_attributes_ok(tag, attrs)
        if not inline:
            for entry in self.stack:
                entry.text_ok = False
        ordinal = len(self.elements) + 1
        element = Element(
            ordinal=ordinal, tag=tag, start=start, start_end=start + len(raw), end_start=None,
            end=start + len(raw), n_starts=1, parent=self.stack[-1].ordinal if self.stack else None,
            blocked=any(entry.tag in _UNITS for entry in self.stack),
        )
        self.elements.append(element)
        if (tag in _VOID and not foreign) or (self_closing and (foreign or tag in ("svg", "math"))):
            element.matched = True
            return
        # A self-closing tag on an HTML element that isn't void (<div/>) opens it, as the browser does.
        self.stack.append(_Open(ordinal, tag, bad=self_closing))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs, False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs, True)

    # --- end tags

    def handle_endtag(self, tag: str) -> None:
        pos = self._offset()
        if not self.page.startswith("</", pos):
            raise SourceError("unreadable", "The page could not be read: a tag was not where the parser said.")
        gt = self.page.find(">", pos)
        if gt < 0:
            return
        self._end(tag, pos, gt + 1)

    def _end(self, tag: str, pos: int, end: int) -> None:
        stack = self.stack
        if self._foreign():
            for i in range(len(stack) - 1, -1, -1):
                if stack[i].tag == tag:
                    self._pop_to(i, pos, end)
                    return
            return
        index: int | None
        if tag == "p":
            index = self._find("p", _BUTTON_SCOPE)
        elif tag in _BLOCK_END:
            index = self._find(tag, _BUTTON_SCOPE if tag == "button" else _DEFAULT_SCOPE)
        elif tag in _TABLE_PARTS:
            index = self._find(tag, frozenset({"html", "template"}) if tag == "table" else _TABLE_SCOPE)
        elif tag == "li":
            index = self._find("li", _LIST_SCOPE)
        elif tag in ("dd", "dt"):
            index = self._find(tag, _DEFAULT_SCOPE)
        elif tag in _HEADINGS:
            index = self._find(_HEADINGS, _DEFAULT_SCOPE)
        elif tag in _FORMATTING:
            index = self._find(tag, _DEFAULT_SCOPE | {"button"})
            if index is not None and index != len(stack) - 1:
                # Misnested formatting: the browser rebuilds the tree (the adoption agency algorithm).
                for entry in stack[index:]:
                    entry.bad = True
                self._finalize(stack.pop(index))
                return
        else:
            index = None
            for i in range(len(stack) - 1, -1, -1):
                if stack[i].tag == tag:
                    index = i
                    break
                if stack[i].tag in _SPECIAL:
                    break  # the browser ignores the end tag
        if index is not None:
            self._pop_to(index, pos, end)

    # --- text, comments and the rest: only what they do to a text edit

    def _not_plain(self) -> None:
        for entry in self.stack:
            entry.text_ok = False

    def handle_comment(self, data: str) -> None:
        self._not_plain()

    def handle_decl(self, decl: str) -> None:
        self._not_plain()

    def handle_pi(self, data: str) -> None:
        self._not_plain()

    def unknown_decl(self, data: str) -> None:
        self._not_plain()

    # --- the result

    def finish(self) -> None:
        self.close()
        while self.stack:
            self._finalize(self.stack.pop())
        region_end = -1
        for element in self.elements:
            ok = (element.matched and not element.bad and not element.blocked
                  and element.tag not in _NEVER_STAMPED and element.start >= region_end)
            text = ok and element.text_ok and element.end_start is not None and element.tag not in _NO_TEXT
            if text:
                inner = self.page[element.start_end:element.end_start]
                text = bool(_VISIBLE_STRIP_RE.sub("", inner).strip())
            element.stampable, element.text_ok = ok, bool(text)
            if text:
                region_end = element.end


class Scan:
    """The elements of a page, by ordinal, from one run of the tokenizer."""

    def __init__(self, page: str) -> None:
        scanner = _Scanner(page)
        scanner.feed(page)
        scanner.finish()
        self.page = page
        self.elements = scanner.elements
        self._starts = [element.start for element in self.elements]

    def stamped(self, ordinal: Any, what: str = "id") -> Element:
        """The stampable element with this ordinal.

        Raises:
            SourceError: The ordinal isn't that of an element the viewer may change.
        """
        if type(ordinal) is not int or not 1 <= ordinal <= len(self.elements):
            raise _invalid(f"{what} {ordinal!r} is not an element of the page.")
        element = self.elements[ordinal - 1]
        if not element.stampable:
            raise _invalid(f"{what} {ordinal} is not an element that can be edited.")
        return element

    def count_starts(self, start: int, end: int) -> int:
        """How many start tags begin in [start, end)."""
        return bisect.bisect_left(self._starts, end) - bisect.bisect_left(self._starts, start)


def scan(page: str) -> Scan:
    """Number the elements of a page and decide which of them may be edited.

    Args:
        page: The stored HTML.

    Raises:
        SourceError: The tokenizer's positions didn't match the page (code "unreadable").
    """
    return Scan(page)


def rev_of(text: str) -> str:
    """The revision of a stored page: the SHA-1 of its text, as hex."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- stamping


def stamp(page: str) -> str:
    """The page with data-ex-id on every element the viewer may edit, and data-ex-text where its text may be edited.

    Only the start tags of those elements change, by one inserted attribute right after the tag name. A page the
    tokenizer can't read is returned as it is (nothing is editable).
    """
    try:
        found = scan(page)
    except SourceError:
        return page
    pieces: list[str] = []
    last = 0
    for element in found.elements:
        if not element.stampable:
            continue
        name = _NAME_RE.match(page, element.start + 1)
        at = name.end() if name else element.start + 1
        pieces.append(page[last:at])
        pieces.append(f' {STAMP_ID}="{element.ordinal}"' + (f" {STAMP_TEXT}" if element.text_ok else ""))
        last = at
    pieces.append(page[last:])
    return "".join(pieces)


_STAMP_RE = re.compile(rf'^(<[^\s/>]+) {STAMP_ID}="\d+"(?: {STAMP_TEXT})?')


def unstamp(page: str) -> str:
    """The page without the stamps `stamp` added: its exact inverse for a page that had none."""
    try:
        found = scan(page)
    except SourceError:
        return page
    pieces: list[str] = []
    last = 0
    for element in found.elements:
        match = _STAMP_RE.match(page[element.start:element.start_end])
        if match:
            pieces.append(page[last:element.start + match.end(1)])
            last = element.start + match.end()
    pieces.append(page[last:])
    return "".join(pieces)


# ---------------------------------------------------------------- styles


def clean_style_changes(changes: Any) -> dict[str, str | None]:
    """Check the changes of a style operation: allowed properties, values that match, null to remove.

    Raises:
        SourceError: The changes aren't an object of 1 to 9 allowed properties with allowed values.
    """
    if not isinstance(changes, dict) or not 1 <= len(changes) <= len(_STYLE_VALUES):
        raise _invalid("set must be an object with 1 to %d style properties." % len(_STYLE_VALUES))
    cleaned: dict[str, str | None] = {}
    for prop, value in changes.items():
        if prop not in _STYLE_VALUES:
            raise _invalid(f"{prop!r} is not a style property that can be set.")
        if value is None:
            cleaned[prop] = None
            continue
        if not isinstance(value, str):
            raise _invalid(f"The value of {prop} must be a string or null.")
        text = " ".join(value.split())
        if not _STYLE_VALUES[prop].match(text):
            raise _invalid(f"{value[:40]!r} is not an allowed value of {prop}.")
        cleaned[prop] = text
    return cleaned


_ENTITY_TAIL = re.compile(r"&[A-Za-z0-9#]{1,32}$")


def _split_declarations(value: str) -> list[str]:
    """Split a style attribute at its top-level semicolons (not inside quotes, brackets or an entity)."""
    pieces: list[str] = []
    depth, quote, begin = 0, "", 0
    for i, char in enumerate(value):
        if quote:
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif char == ";" and depth == 0 and not _ENTITY_TAIL.search(value[max(begin, i - 34):i]):
            pieces.append(value[begin:i])
            begin = i + 1
    pieces.append(value[begin:])
    return pieces


def _declaration_name(piece: str) -> str | None:
    return piece.split(":", 1)[0].strip().lower() if ":" in piece else None


def merge_style(existing: str | None, changes: dict[str, str | None]) -> str:
    """Set or remove declarations in a style attribute's text, leaving the others as they are.

    Args:
        existing: The attribute's current value (None or "" for none).
        changes: Property to value, or to None to remove it; checked with `clean_style_changes`.

    Returns:
        The new attribute value ("" when no declaration is left).

    Raises:
        SourceError: A property or value isn't allowed.
    """
    changes = clean_style_changes(changes)
    pieces = _split_declarations(existing or "")
    for prop, value in changes.items():
        found = [i for i, piece in enumerate(pieces) if _declaration_name(piece) == prop]
        if value is None:
            for i in reversed(found):
                del pieces[i]
            continue
        text = f"{prop}: {value}"
        if found:
            old = pieces[found[0]]
            pieces[found[0]] = old[:len(old) - len(old.lstrip())] + text
            for i in reversed(found[1:]):
                del pieces[i]
            continue
        if not any(piece.strip() for piece in pieces):
            pieces = [text]
        elif not pieces[-1].strip():  # after a trailing semicolon
            pieces.insert(len(pieces) - 1, " " + text)
        else:
            pieces.append(" " + text)
    if not any(piece.strip() for piece in pieces):
        return ""
    return ";".join(pieces).strip()


def _restyle_tag(raw: str, changes: dict[str, str | None]) -> str:
    """A start tag with its style attribute changed (added after the tag name when it has none, removed when empty)."""
    name = _NAME_RE.match(raw, 1)
    name_end = name.end() if name else 1
    found = None
    for attr in _ATTR_RE.finditer(raw, name_end, len(raw) - 1):
        if attr.group(1).lower() == "style":
            found = attr
            break
    current = ""
    quote = '"'
    if found:
        if found.group(3) is not None:
            current = found.group(3)
        elif found.group(4) is not None:
            current, quote = found.group(4), "'"
        elif found.group(5) is not None:
            current = found.group(5)
    merged = merge_style(current, changes)
    if not found:
        if not merged:
            return raw
        return raw[:name_end] + f' style="{merged.replace(chr(34), "&quot;")}"' + raw[name_end:]
    if not merged:
        begin = found.start()
        while begin > name_end and raw[begin - 1].isspace():
            begin -= 1
        return raw[:begin] + raw[found.end():]
    escaped = merged.replace(quote, "&quot;" if quote == '"' else "&#39;")
    return raw[:found.start()] + f"style={quote}{escaped}{quote}" + raw[found.end():]


def _clean_inline_style(value: str, strict: bool) -> str | None:
    """The declarations of a style attribute that a text edit may carry, or None (strict) when others are present."""
    kept: list[str] = []
    for piece in _split_declarations(value):
        if not piece.strip():
            continue
        name = _declaration_name(piece)
        text = " ".join(piece.split(":", 1)[1].split()) if name else ""
        if name in _INLINE_STYLE_PROPERTIES and _STYLE_VALUES[name].match(text):
            kept.append(f"{name}: {text}")
        elif strict:
            return None
    return "; ".join(kept)


def _inline_attributes_ok(tag: str, attrs: list[tuple[str, str | None]]) -> bool:
    """Whether an inline tag carries only what a text edit keeps, so editing the text loses nothing."""
    for name, value in attrs:
        if value is None:
            return False
        if name == "class" and tag != "br" and _CLASS_RE.match(value):
            continue
        if name == "style" and tag == "span" and _clean_inline_style(value, True) is not None:
            continue
        if name == "href" and tag == "a" and _HREF_RE.match(value.strip()):
            continue
        return False
    return True


# ---------------------------------------------------------------- inline text


class _Sanitizer(HTMLParser):
    """Rebuilds a fragment of inline markup, keeping only the allowlist and balancing the tags."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.open: list[tuple[str, bool]] = []  # (tag, written)
        self.skipping: str | None = None
        self.skip_depth = 0
        self.starts = 0

    @staticmethod
    def _text(data: str) -> str:
        data = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", data)
        return html_lib.escape(data, quote=False).replace("\xa0", "&nbsp;")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.skipping:
            if tag == self.skipping:
                self.skip_depth += 1
            return
        if tag in _DROP_CONTENT:
            self.skipping, self.skip_depth = tag, 1
            return
        if tag == "br":
            self.out.append("<br>")
            self.starts += 1
            return
        if tag not in _INLINE_TAGS:
            return  # an unknown tag: its text stays
        parts: list[str] = []
        written = True
        for name, value in attrs:
            value = (value or "").strip()
            if name == "class" and _CLASS_RE.match(value):
                parts.append(f' class="{html_lib.escape(value, quote=True)}"')
            elif name == "style" and tag == "span":
                style = _clean_inline_style(value, False)
                if style:
                    parts.append(f' style="{html_lib.escape(style, quote=True)}"')
            elif name == "href" and tag == "a" and _HREF_RE.match(value):
                parts.append(f' href="{html_lib.escape(value, quote=True)}"')
        if tag == "a" and (any(t == "a" and w for t, w in self.open) or not any(p.startswith(" href=") for p in parts)):
            written = False
        if written:
            self.out.append(f"<{tag}{''.join(parts)}>")
            self.starts += 1
        self.open.append((tag, written))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            self.handle_starttag(tag, attrs)
        elif tag in _INLINE_TAGS and not self.skipping:
            self.handle_starttag(tag, attrs)
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if self.skipping:
            if tag == self.skipping:
                self.skip_depth -= 1
                if not self.skip_depth:
                    self.skipping = None
            return
        for i in range(len(self.open) - 1, -1, -1):
            if self.open[i][0] == tag:
                while len(self.open) > i:
                    name, written = self.open.pop()
                    if written:
                        self.out.append(f"</{name}>")
                return

    def handle_data(self, data: str) -> None:
        if not self.skipping:
            self.out.append(self._text(data))

    def finish(self) -> str:
        self.close()
        while self.open:
            name, written = self.open.pop()
            if written:
                self.out.append(f"</{name}>")
        return "".join(self.out)


def _sanitize(fragment: str) -> tuple[str, int]:
    """The clean fragment and how many start tags it holds."""
    cleaner = _Sanitizer()
    cleaner.feed(fragment)
    text = cleaner.finish()
    return text, cleaner.starts


def sanitize_inline(fragment: str) -> str:
    """A fragment of inline HTML reduced to b, i, u, strong, em, s, sub, sup, br, code, span and a.

    Text is escaped. A span keeps its class and the text styles (color, font-weight, font-style, font-size,
    text-decoration); an a keeps its class and an http, https, mailto or #anchor href; everything else is dropped
    (the text of an unknown tag stays, a script's does not). The result is balanced.
    """
    return _sanitize(fragment)[0]


# ---------------------------------------------------------------- operations


def _int(value: Any, what: str) -> int:
    if type(value) is not int or value < 1:
        raise _invalid(f"{what} must be a positive whole number.")
    return value


def _ids(value: Any, what: str = "ids") -> list[int]:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_IDS:
        raise _invalid(f"{what} must be a list of 1 to {MAX_IDS} element numbers.")
    return list(dict.fromkeys(_int(item, what) for item in value))


def _only(op: dict[str, Any], required: set[str], optional: frozenset[str] = frozenset()) -> None:
    extra = set(op) - required - optional - {"op"}
    missing = required - set(op)
    if extra or missing:
        raise _invalid(f"A {op['op']} operation takes {', '.join(sorted(required | optional))}"
                       f"{'; got ' + ', '.join(sorted(extra)) if extra else '; missing ' + ', '.join(sorted(missing))}.")


def validate_ops(ops: Any) -> list[dict[str, Any]]:
    """Check a list of operations strictly and return clean copies.

    Raises:
        SourceError: The list is empty or over 50, or an operation has an unknown name, a missing, extra or
            wrongly typed field, a style that isn't allowed, or text that is too long.
    """
    if not isinstance(ops, list) or not 1 <= len(ops) <= MAX_OPS:
        raise _invalid(f"ops must be a list of 1 to {MAX_OPS} operations.")
    clean: list[dict[str, Any]] = []
    for op in ops:
        if not isinstance(op, dict) or not isinstance(op.get("op"), str):
            raise _invalid("Each operation must be an object with an op name.")
        name = op["op"]
        if name == "style":
            _only(op, {"id", "set"})
            clean.append({"op": name, "id": _int(op["id"], "id"), "set": clean_style_changes(op["set"])})
        elif name == "text":
            _only(op, {"id", "html"})
            if not isinstance(op["html"], str) or len(op["html"]) > MAX_TEXT_HTML_CHARS:
                raise _invalid(f"html must be a string of at most {MAX_TEXT_HTML_CHARS} characters.")
            clean.append({"op": name, "id": _int(op["id"], "id"), "html": op["html"]})
        elif name in ("delete", "duplicate"):
            _only(op, {"ids"})
            clean.append({"op": name, "ids": _ids(op["ids"])})
        elif name == "move":
            _only(op, {"id"}, frozenset({"before", "after"}))
            if ("before" in op) == ("after" in op):
                raise _invalid("A move takes exactly one of before and after.")
            place = "before" if "before" in op else "after"
            clean.append({"op": name, "id": _int(op["id"], "id"), place: _int(op[place], place)})
        elif name == "paste":
            _only(op, {"ids", "after"})
            clean.append({"op": name, "ids": _ids(op["ids"]), "after": _int(op["after"], "after")})
        elif name == "insert":
            _only(op, {"after", "tag", "text"}, frozenset({"body"}))
            text = op["text"]
            if op.get("tag") not in INSERT_TAGS:
                raise _invalid(f"tag must be one of: {', '.join(INSERT_TAGS)}.")
            if not isinstance(text, str) or not 1 <= len(text) <= MAX_INSERT_CHARS or not text.strip():
                raise _invalid(f"text must be a non-empty string of at most {MAX_INSERT_CHARS} characters.")
            item = {"op": name, "after": _int(op["after"], "after"), "tag": op["tag"], "text": text}
            body = op.get("body")
            if op["tag"] in ("section", "slide"):
                if not isinstance(body, str) or not 1 <= len(body) <= MAX_INSERT_CHARS or not body.strip():
                    raise _invalid(f"body must be a non-empty string of at most {MAX_INSERT_CHARS} characters.")
                item["body"] = body
            elif body is not None:
                raise _invalid("body is only for a section or a slide.")
            clean.append(item)
        else:
            raise _invalid(f"{name!r} is not an operation.")
    return clean


def is_structural(ops: list[dict[str, Any]]) -> bool:
    """Whether any operation moves, adds or removes elements (the viewer reloads the page after those)."""
    return any(op.get("op") in STRUCTURAL_OPS for op in ops)


def _ws_end(page: str, at: int) -> int:
    """The end of the run of whitespace that starts at an offset."""
    return at + len(page[at:]) - len(page[at:].lstrip())


def _removal(page: str, element: Element) -> tuple[int, int]:
    """The span to cut out to remove an element: its line(s) when it stands alone on them, else it and the
    whitespace after it."""
    after = _ws_end(page, element.end)
    newline = page.rfind("\n", 0, element.start)
    alone = newline >= 0 and not page[newline + 1:element.start].strip(" \t")
    if alone and "\n" in page[element.end:after]:
        return newline + 1, element.end + page[element.end:after].index("\n") + 1
    return element.start, after


def _line_break(page: str, at: int) -> str:
    """The line break plus indentation that places a new element on its own line before offset at; "" if it isn't."""
    newline = page.rfind("\n", 0, at)
    if newline < 0:
        return ""
    indent = page[newline + 1:at]
    if indent.strip(" \t"):
        return ""
    return ("\r\n" if page[newline - 1:newline] == "\r" else "\n") + indent


def _contains(outer: Element, inner: Element) -> bool:
    return outer.start <= inner.start and inner.end <= outer.end


def _top_level(found: Scan, ids: list[int], what: str = "ids") -> list[Element]:
    """The elements of the ids in document order, leaving out any that sit inside another of them."""
    elements = sorted((found.stamped(i, what) for i in ids), key=lambda e: e.start)
    kept: list[Element] = []
    for element in elements:
        if not kept or not _contains(kept[-1], element):
            kept.append(element)
    return kept


def _splice(page: str, edits: list[tuple[int, int, str]]) -> str:
    """Apply replacements (start, end, text) given on offsets of the original page, back to front."""
    for start, end, text in sorted(edits, key=lambda edit: (edit[0], edit[1]), reverse=True):
        page = page[:start] + text + page[end:]
    return page


def _apply_styles(page: str, ops: list[dict[str, Any]]) -> str:
    found = scan(page)
    changes: dict[int, dict[str, str | None]] = {}
    for op in ops:
        found.stamped(op["id"])
        changes.setdefault(op["id"], {}).update(op["set"])
    edits = []
    for ordinal, merged in changes.items():
        element = found.elements[ordinal - 1]
        raw = page[element.start:element.start_end]
        edits.append((element.start, element.start_end, _restyle_tag(raw, merged)))
    return _splice(page, edits)


def _apply_text(page: str, op: dict[str, Any]) -> tuple[str, list[dict[str, int]], list[int]]:
    found = scan(page)
    element = found.stamped(op["id"])
    if not element.text_ok or element.end_start is None:
        raise _invalid(f"Element {op['id']} can't be edited as text.")
    fragment, starts = _sanitize(op["html"])
    old = found.count_starts(element.start_end, element.end_start)
    shifts = [{"from": element.ordinal + old + 1, "by": starts - old}] if starts != old else []
    return page[:element.start_end] + fragment + page[element.end_start:], shifts, []


def _apply_delete(page: str, op: dict[str, Any]) -> tuple[str, list[dict[str, int]], list[int]]:
    found = scan(page)
    doomed = _top_level(found, op["ids"])
    edits = [(*_removal(page, element), "") for element in doomed]
    shifts = [{"from": e.ordinal + e.n_starts, "by": -e.n_starts} for e in reversed(doomed)]
    return _splice(page, edits), shifts, []


def _apply_move(page: str, op: dict[str, Any]) -> tuple[str, list[dict[str, int]], list[int]]:
    found = scan(page)
    element = found.stamped(op["id"])
    place = "before" if "before" in op else "after"
    target = found.stamped(op[place], place)
    if _contains(element, target):
        raise _invalid("An element can't be moved into itself.")
    raw = page[element.start:element.start_end]
    moved = _restyle_tag(raw, {"translate": None}) + page[element.start_end:element.end]
    gap = _line_break(page, target.start)
    if place == "before":
        at, text = target.start, moved + gap
        first = target.ordinal
    else:
        at, text = target.end, gap + moved
        first = target.ordinal + target.n_starts
    if element.start < at:
        first -= element.n_starts
    edits = [(*_removal(page, element), ""), (at, at, text)]
    return _splice(page, edits), [], [first]


def _copies(page: str, elements: list[Element]) -> tuple[str, int]:
    """The source of elements, one per line break, and how many start tags it holds."""
    return "".join(page[e.start:e.end] for e in elements), sum(e.n_starts for e in elements)


def _apply_duplicate(page: str, op: dict[str, Any]) -> tuple[str, list[dict[str, int]], list[int]]:
    found = scan(page)
    originals = _top_level(found, op["ids"])
    edits, shifts, new_ids, added = [], [], [], 0
    for element in originals:
        edits.append((element.end, element.end, _line_break(page, element.start) + page[element.start:element.end]))
        new_ids.append(element.ordinal + element.n_starts + added)
        added += element.n_starts
    for element in reversed(originals):
        shifts.append({"from": element.ordinal + element.n_starts, "by": element.n_starts})
    return _splice(page, edits), shifts, new_ids


def _apply_paste(page: str, op: dict[str, Any]) -> tuple[str, list[dict[str, int]], list[int]]:
    found = scan(page)
    originals = _top_level(found, op["ids"])
    after = found.stamped(op["after"], "after")
    if any(element is not after and _contains(element, after) for element in originals):
        raise _invalid("Elements can't be pasted into themselves.")
    gap = _line_break(page, after.start)
    text = "".join(gap + page[e.start:e.end] for e in originals)
    first = after.ordinal + after.n_starts
    new_ids, total = [], 0
    for element in originals:
        new_ids.append(first + total)
        total += element.n_starts
    return _splice(page, [(after.end, after.end, text)]), [{"from": first, "by": total}], new_ids


def _apply_insert(page: str, op: dict[str, Any]) -> tuple[str, list[dict[str, int]], list[int]]:
    found = scan(page)
    after = found.stamped(op["after"], "after")
    text = _plain(op["text"])
    first = after.ordinal + after.n_starts
    if op["tag"] == "section":  # a new section: a heading and a paragraph
        brk = _line_break(page, after.start)
        new = f"{brk}<h2>{text}</h2>{brk}<p>{_plain(op['body'])}</p>"
        return _splice(page, [(after.end, after.end, new)]), [{"from": first, "by": 2}], [first]
    if op["tag"] == "slide":  # a new slide: its section, with a heading and a paragraph
        brk = _line_break(page, after.start)
        new = f'{brk}<section class="ex-slide">{brk}<h2>{text}</h2>{brk}<p>{_plain(op["body"])}</p>{brk}</section>'
        # new_ids names the heading, which the viewer selects (the section is the slide's body, not something to edit)
        return _splice(page, [(after.end, after.end, new)]), [{"from": first, "by": 3}], [first + 1]
    new = f"{_line_break(page, after.start)}<{op['tag']}>{text}</{op['tag']}>"
    return _splice(page, [(after.end, after.end, new)]), [{"from": first, "by": 1}], [first]


def _plain(text: str) -> str:
    """Text typed into the viewer, on one line and escaped."""
    return html_lib.escape(re.sub(r"\s+", " ", text).strip(), quote=False)


_APPLY = {"text": _apply_text, "delete": _apply_delete, "move": _apply_move, "duplicate": _apply_duplicate,
          "paste": _apply_paste, "insert": _apply_insert}


def apply_ops(page: str, ops: Any) -> tuple[str, list[dict[str, int]], list[int]]:
    """Apply edit operations to a stored page, in order.

    Each operation sees the page as the one before left it: its ids are the ordinals of that page. The bytes of
    the page outside the touched elements are kept.

    Args:
        page: The stored HTML (not stamped).
        ops: The operations: style {id, set}, text {id, html}, delete {ids}, move {id, before | after},
            duplicate {ids}, paste {ids, after} and insert {after, tag, text[, body]}; 1 to 50 of them.

    Returns:
        The new page; the shifts to apply in order to the ids of the page before (every id >= from adds by; a
        move changes ids in a way shifts can't say, and gives none); and the ids of the elements the last
        structural operation added or moved.

    Raises:
        SourceError: An operation is malformed or names an element that can't be changed.
    """
    clean = validate_ops(ops)
    shifts: list[dict[str, int]] = []
    new_ids: list[int] = []
    i = 0
    while i < len(clean):
        if clean[i]["op"] == "style":
            j = i
            while j < len(clean) and clean[j]["op"] == "style":
                j += 1
            page = _apply_styles(page, clean[i:j])
            i = j
            continue
        page, more, added = _APPLY[clean[i]["op"]](page, clean[i])
        shifts.extend(more)
        if clean[i]["op"] in STRUCTURAL_OPS:
            new_ids = added
        i += 1
    return page, shifts, new_ids
