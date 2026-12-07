"""The page kit: what the host adds to an exhibit page before it is shown, checked or laid out.

The scripts and styles live in `jiuwenswarm/resources/exhibit/kit/` as plain .js and .css files (read once and cached);
this module wraps them in script and style tags, fills in their placeholders and inserts them into the page's head.
The charts, diagrams and page images use the libraries in `resources/exhibit/lib/`, which a page loads from the base
URL the host sets in `window.__exhibitLibBase`. Standard library only: no openjiuwen imports.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from jiuwenswarm.common.exhibit import exhibits, source

RESOURCES_DIR = Path(__file__).resolve().parents[2] / "resources" / "exhibit"
KIT_DIR = RESOURCES_DIR / "kit"
LIB_DIR = RESOURCES_DIR / "lib"

FRAME_SANDBOX = "allow-scripts allow-popups"

# The colours the chart and diagram kits give a series, a branch or a set, after the page's accent.
PALETTE = ["#4f7cff", "#f2994a", "#27ae60", "#eb5757", "#9b51e0", "#2d9cdb", "#d4a017", "#e05fa6", "#16a085", "#8d6e63"]
SKILL_COLORS = "--bg:#ffffff;--fg:#1d1d1b;--muted:#6b6b66;--line:#e2e2dc;--accent:#ff8821;--accent-ink:#b85500"

# Escapes for JSON placed inside a script tag: a "<" must not end the script, and U+2028 and U+2029 are
# line breaks to JavaScript.
_ESC_LT = "\\u" "003c"
_ESC_LS = "\\u" "2028"
_ESC_PS = "\\u" "2029"


def page_csp(asset_base: str = "") -> str:
    """The content security policy of an exhibit page.

    Pages may run inline scripts and load the host's own libraries from `asset_base`; nothing else comes from the
    network, images are limited to data and blob URLs, and fetch, XHR and WebSocket are blocked, so saved data has
    no easy way out. The sandbox restrictions go on the iframe (see FRAME_SANDBOX), not in this policy.

    Args:
        asset_base: The origin (or scheme, like "file:") the libraries are served from; empty for none.

    Returns:
        The policy text, for a Content-Security-Policy header or a meta tag.
    """
    source = f" {asset_base}" if asset_base else ""
    return "; ".join(
        [
            "default-src 'none'",
            f"script-src 'unsafe-inline' 'unsafe-eval'{source}",
            f"style-src 'unsafe-inline'{source}",
            "font-src data:",
            "img-src data: blob:",
            "media-src data: blob:",
            "connect-src 'none'",
            "form-action 'none'",
            "frame-src 'none'",
            "base-uri 'none'",
        ]
    )


# ---------------------------------------------------------------- resource files


@lru_cache(maxsize=None)
def _text(name: str) -> str:
    """The text of a kit file, exactly as stored."""
    return (KIT_DIR / name).read_bytes().decode("utf-8")


def _script(name: str) -> str:
    return "<script>" + _text(name) + "</script>"


def _style(kit: str, name: str) -> str:
    return f'<style data-exhibit-kit="{kit}">\n' + _text(name) + "\n</style>"


@lru_cache(maxsize=None)
def libraries() -> dict[str, dict[str, Any]]:
    """The vendored libraries, from LIBS.json: name to file, version, sha256, size, source and license."""
    return json.loads((LIB_DIR / "LIBS.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def build_id() -> str:
    """Identifies this version of the kit (its files and this module), so layouts kept for an older one are redone."""
    digest = hashlib.sha256(Path(__file__).read_bytes())
    for file in sorted(KIT_DIR.iterdir()):
        digest.update(file.name.encode("utf-8"))
        digest.update(file.read_bytes())
    return digest.hexdigest()[:12]


def diagram_look() -> str:
    """'neo' (the default: neo look, ELK layout) or 'classic' (classic look, dagre layout).

    A hidden setting: the EXHIBIT_DIAGRAM_LOOK environment variable.
    """
    return "classic" if os.environ.get("EXHIBIT_DIAGRAM_LOOK") == "classic" else "neo"


def page_version() -> str:
    """The kit build and diagram look, which decide how a page is drawn and laid out."""
    return f"{build_id()}-{diagram_look()}"


# ---------------------------------------------------------------- kits and their triggers

# Loads a library for the kit scripts from the base URL in window.__exhibitLibBase.
# window.__exhibitLoad(name, check) resolves with check() once it returns the library.


def _lib_loader_script() -> str:
    names = {name: {"file": lib["file"]} for name, lib in libraries().items()}
    return "<script>" + _text("lib-loader.js").replace("__LIBS__", json.dumps(names)) + "</script>"


# The chart kit: exhibit.chart(target, spec) draws a chart with Apache ECharts and good interaction defaults, so
# the agent describes the data instead of hand-writing chart code. Added to any page that calls exhibit.chart(.
def _chart_kit_script() -> str:
    return _lib_loader_script() + "<script>" + _text("chart-kit.js").replace("__PALETTE__", json.dumps(PALETTE)) + "</script>"


def uses_chart_kit(page: str) -> bool:
    """Whether the page draws charts with exhibit.chart."""
    return "exhibit.chart(" in page


# Page parts: ready-made styles for the things agents kept building by hand, each time differently. Added only to
# pages that use an ex- part, at the top of <head>, as plain class rules: a page's blanket reset is less specific
# and loses, while the page's own rules for a part come later and win, so a part can be restyled.
_PARTS_CLASS = re.compile(r"""class\s*=\s*["'](?:[^"']*\s)?ex-(?:callout|panel|stats|stat|quote|source|tag|compare|terms|steps|meta|score|caption|cite|refs)\b""", re.I)
_HEXAGON = ("url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Cpolygon "
            "points='16,3.5 26.8,9.75 26.8,22.25 16,28.5 5.2,22.25 5.2,9.75' fill='none' stroke='black' stroke-width='1.5'/%3E"
            "%3Cg fill='black'%3E%3Ccircle cx='16' cy='3.5' r='2.4'/%3E%3Ccircle cx='26.8' cy='9.75' r='2.4'/%3E%3Ccircle "
            "cx='26.8' cy='22.25' r='2.4'/%3E%3Ccircle cx='16' cy='28.5' r='2.4'/%3E%3Ccircle cx='5.2' cy='22.25' r='2.4'/%3E"
            "%3Ccircle cx='5.2' cy='9.75' r='2.4'/%3E%3C/g%3E%3C/svg%3E\") center/contain no-repeat")


def _parts_style() -> str:
    return _style("parts", "parts.css").replace("HEXAGON", _HEXAGON)


def uses_page_parts(page: str) -> bool:
    """Whether the page uses Exhibit's ready-made page parts (ex-callout, ex-stats and so on)."""
    return _PARTS_CLASS.search(page) is not None


# The diagram kit: every <pre class="exhibit-diagram"> holds Mermaid text, which is drawn with Mermaid in the page's
# colours (light and dark), in one look for every exhibit (see diagram_look).
DIAGRAM_BLOCK = re.compile(r"<pre\b([^>]*\bclass=[\"'][^\"']*\bexhibit-diagram\b[^\"']*[\"'][^>]*)>(.*?)</pre>", re.I | re.S)


def uses_diagram_kit(page: str) -> bool:
    """Whether the page has Mermaid diagrams for the kit to draw."""
    return DIAGRAM_BLOCK.search(page) is not None


def _diagram_kit_script() -> str:
    look = diagram_look()
    script = _lib_loader_script() + "<script>" + _text("diagram-kit.js") + "</script>"
    return script.replace("__PALETTE__", json.dumps(PALETTE)).replace("__LOOK__", look).replace("__LAYOUT__", "elk" if look == "neo" else "dagre")


# Default font: pages that set no font got the browser's default serif. Every page gets the system sans and
# monospace, with zero specificity (:where) at the top of <head>, so any font the page sets still wins. A page that
# draws with var(--fg) and friends but never declares them gets the skill's light values the same way.
def _base_font_style() -> str:
    return '<style data-exhibit-kit="font">' + _text("font.css").replace("__SKILL_COLORS__", SKILL_COLORS) + "</style>"


def _scrollbar_style() -> str:
    return '<style data-exhibit-kit="scrollbar">' + _text("scrollbar.css") + "</style>"


def _slides_script(thumbnail: bool) -> str:
    return _script("slides.js").replace("__THUMB__", "true" if thumbnail else "false")


# Copy reference and Quote: the host's mark (the hexagon from its logo) in outline, for something you take to the
# agent in a chat.
_AGENT_ICON = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
    'stroke-linejoin="round" aria-hidden="true"><path d="M12 20.4 5 16.4V7.6L12 3.6l7 4v8"/>'
    '<circle cx="12" cy="11.9" r="2.7"/><path d="M14 13.8l5 1.8"/><g fill="currentColor" stroke="none">'
    '<circle cx="12" cy="3.6" r="1.6"/><circle cx="5" cy="7.6" r="1.6"/><circle cx="19" cy="7.6" r="1.6"/>'
    '<circle cx="5" cy="16.4" r="1.6"/><circle cx="19" cy="15.6" r="1.6"/><circle cx="12" cy="20.4" r="1.6"/></g></svg>'
)
_PENCIL_ICON = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
    'stroke-linejoin="round" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>'
)
_EXPORT_ICON = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
    'stroke-linejoin="round" aria-hidden="true"><path d="M12 4v11"/><path d="M7.5 10.5L12 15l4.5-4.5"/>'
    '<path d="M5 19h14"/></svg>'
)
_COPY_ICON = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
    'stroke-linejoin="round" aria-hidden="true"><rect x="8.5" y="8.5" width="11.5" height="11.5" rx="2"/>'
    '<path d="M15.5 8.5V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v7.5a2 2 0 0 0 2 2h2.5"/></svg>'
)


# The item rail's labels in the viewer's languages ({kind}, {name} and {n} are filled in by items.js).
ITEM_LABELS = {
    "en": {
        "export": "Export", "edit": "Edit data", "ref": "Mention in chat", "copy": "Copy",
        "exportItem": "Export the {kind} “{name}”", "editItem": "Edit the data of the {kind} “{name}”",
        "refItem": "Mention the {kind} “{name}” in the chat", "copyItem": "Copy the {kind}",
        "copyNamed": "Copy the {kind} “{name}”",
        "kinds": {"chart": "chart", "diagram": "diagram", "drawing": "drawing", "callout": "callout", "panel": "panel",
                  "code": "code block"},
        "numbered": {"chart": "Chart {n}", "diagram": "Diagram {n}", "drawing": "Drawing {n}"},
    },
    "zh": {
        "export": "导出", "edit": "编辑数据", "ref": "在对话中引用", "copy": "复制",
        "exportItem": "导出{kind}“{name}”", "editItem": "编辑{kind}“{name}”的数据",
        "refItem": "在对话中引用{kind}“{name}”", "copyItem": "复制{kind}", "copyNamed": "复制{kind}“{name}”",
        "kinds": {"chart": "图表", "diagram": "图示", "drawing": "绘图", "callout": "提示框", "panel": "面板",
                  "code": "代码块"},
        "numbered": {"chart": "图表 {n}", "diagram": "图示 {n}", "drawing": "绘图 {n}"},
    },
}
LANGUAGES = tuple(ITEM_LABELS)


def _items_script(lang: str = "en") -> str:
    icons = {"export": _EXPORT_ICON, "edit": _PENCIL_ICON, "ref": _AGENT_ICON, "copy": _COPY_ICON}
    labels = json.dumps(ITEM_LABELS.get(lang, ITEM_LABELS["en"]), ensure_ascii=False).replace("<", _ESC_LT)
    return _script("items.js").replace("__ICONS__", json.dumps(icons)).replace("__LABELS__", labels)


# Item rail (freeform pages): Export, Edit data and Reference beside each kit chart and diagram. Charts and diagrams
# get it, and so do pages with callouts, panels or code blocks (a Copy button) and pages with their own SVG or canvas
# drawings (Export and Reference): SVG or canvas in the page, made by its scripts or by a library it loads.
_TEXT_ITEM_RE = re.compile(r"""<pre[\s>]|class\s*=\s*["'][^"']*\bex-(?:callout|panel)\b""", re.I)
_DRAWING_RE = re.compile(r"""<svg\b|<canvas\b|createElement(?:NS)?\(\s*(?:[^,)]*,\s*)?["'](?:canvas|svg)["']|"""
                         r"""<script\b[^>]*\b(?:src\s*=|type\s*=\s*["']?module)""", re.I)


def has_items(page: str) -> bool:
    """Whether a page gets the viewer's item rail: freeform pages with charts, diagrams, text items or drawings."""
    return exhibits.page_kind(page) == "" and (uses_chart_kit(page) or uses_diagram_kit(page)
                                            or bool(_TEXT_ITEM_RE.search(page)) or bool(_DRAWING_RE.search(page)))


# Charts and graphs pages: draws each chart in the page's exhibit-charts block with exhibit.chart, in a card.
# Slide navigation and document pages for the old presets: added by the host, so every deck gets the same controls
# and an agent can't change or break them.
def _preset_scripts(page: str, thumbnail: bool) -> str:
    """What the host adds to a page: slide navigation or document pages for a preset, and the chart kit when the
    page calls exhibit.chart(. Goes after the bridge, which defines window.exhibit."""
    kind = exhibits.page_kind(page)
    scripts = _base_font_style() + (_chart_kit_script() if uses_chart_kit(page) or kind == "charts" else "")
    if uses_page_parts(page):
        scripts += _parts_style()
    if uses_diagram_kit(page):
        scripts += _diagram_kit_script()
    if kind == "charts":
        scripts += _script("charts.js")
    if kind == "slides":
        scripts += _slides_script(thumbnail)
    elif kind == "document":
        scripts += _script("document.js")
    return scripts


# What a freeform page gets to be laid out as slides or document pages (for the viewer's Slides and Document views).
def _mold_document() -> str:
    return _style("mold", "mold-document.css") + "\n<script>" + _text("mold-document.js") + "</script>"


def mold_scripts(mold: str, view: bool = False, thumbnail: bool = False) -> str:
    """What a page gets to be laid out as slides or document pages.

    Args:
        mold: "slides" or "document".
        view: True for the viewer's Slides and Document views, where the slides are shown one at a time with the
            deck controls and the page sends thumbnails; False for a printed copy.
        thumbnail: With view, a gallery picture of the view: the first slide or page, with no controls and no
            thumbnails sent.

    Raises:
        KeyError: The mold isn't "slides" or "document".
    """
    if mold == "slides":
        scripts = _script("mold-blocks.js") + _style("mold", "mold-slides.css") + _script("mold-slides.js")
    elif mold == "document":
        scripts = _script("mold-blocks.js") + _mold_document() + _script("document.js")
    else:
        raise KeyError(mold)
    if view and mold == "slides":
        scripts = "<script>window.__exhibitMoldView = true</script>" + scripts + _slides_script(thumbnail)
    if view and not thumbnail:
        scripts += _script("thumbs.js")
    return scripts


# ---------------------------------------------------------------- injection

_HEAD_RE = re.compile(r"<head(?=[\s>/])[^>]*>", re.IGNORECASE)


def insert_in_head(page: str, text: str) -> str:
    """Insert text right after the page's <head> tag (or at the start when it has none).

    Skips <header> and anything inside an HTML comment: preset guidance comments mention <header>.
    """
    for match in _HEAD_RE.finditer(page):
        if page.rfind("<!--", 0, match.start()) > page.rfind("-->", 0, match.start()):
            continue  # inside a comment
        return page[: match.end()] + text + page[match.end():]
    return text + page


def _standalone_bridge(exhibit_id: str) -> str:
    """window.exhibit working on a copy of the exhibit's saved data, for pages with no viewer around them.

    Used by the page check, where saving through the viewer would fail and be reported as an error the agent then
    "fixes" on a working page.
    """
    data = json.dumps(exhibits.saved_data_or_empty(exhibit_id), ensure_ascii=False)
    data = data.replace("<", _ESC_LT).replace("\N{LINE SEPARATOR}", _ESC_LS).replace("\N{PARAGRAPH SEPARATOR}", _ESC_PS)
    return _script("standalone-bridge.js").replace("__DATA__", data)


# ---------------------------------------------------------------- exported files

# Libraries that are put inside an exported page, by the kit that needs them: an exported file has no host to load
# them from, and must work offline when it is opened later.
_INLINE_LIBS = {"echarts": uses_chart_kit, "mermaid": uses_diagram_kit}


@lru_cache(maxsize=None)
def _inline_library(name: str) -> str:
    """The source of a vendored library, safe to put inside a script tag."""
    source = (LIB_DIR / libraries()[name]["file"]).read_bytes().decode("utf-8")
    # "</script" would end the tag, and "<!--" followed by "<script" would hide the end of it: write both with a
    # backslash, which means the same inside a JavaScript string or regular expression.
    source = re.sub(r"</(script)", r"<\\/\1", source, flags=re.I)
    return source.replace("<!--", "<\\!--")


def library_scripts(page: str) -> str:
    """The libraries a page's kits need, inside script tags, for a file that has no host to load them from.

    A library that is already there makes the kit's loader (window.__exhibitLoad) skip loading it, so the kits run
    unchanged.

    Args:
        page: The exhibit's HTML document.

    Returns:
        The script tags, or an empty string when the page needs no library.
    """
    needed = {name for name, uses in _INLINE_LIBS.items() if uses(page)}
    if exhibits.page_kind(page) == "charts":
        needed.add("echarts")
    return "".join(f'<script data-exhibit-lib="{name}">{_inline_library(name)}</script>' for name in sorted(needed))


def item_only_script(item: str) -> str:
    """The script that hides everything on the page except one chart or diagram, once the page has drawn it.

    Args:
        item: The item's id, as the item rail names it ("chart:sales", "diagram:2").
    """
    wanted = json.dumps(item).replace("<", _ESC_LT).replace("\N{LINE SEPARATOR}", _ESC_LS).replace("\N{PARAGRAPH SEPARATOR}", _ESC_PS)
    return _script("item-only.js").replace("__ITEM__", wanted)


def standalone_scripts(page: str, exhibit_id: str, item: str | None = None) -> str:
    """What an exported page gets: its libraries, its saved data as window.exhibit, and the kits.

    There is no viewer around an exported page, so window.exhibit works on a copy of the saved data taken now; changes
    last until the page is closed. A preset deck draws its own slide buttons.

    Args:
        page: The exhibit's HTML document.
        exhibit_id: The exhibit, whose saved data is copied in.
        item: One chart or diagram to show alone ("chart:sales"); None for the whole page.

    Returns:
        The scripts and styles, for insert_in_head.
    """
    scripts = library_scripts(page) + _standalone_bridge(exhibit_id)
    if item:
        scripts += _items_script() + item_only_script(item)
    return scripts + _preset_scripts(page, False)


def _lib_base_script(lib_base: str) -> str:
    return "<script>window.__exhibitLibBase = " + json.dumps(lib_base).replace("<", _ESC_LT) + ";</script>"


def inject_bridge(page: str, thumbnail: bool = False, check: bool = False, exhibit_id: str | None = None,
                  outline: bool = False, snapshot: bool = False, lib_base: str = "", *, lang: str = "en") -> str:
    """Add the host's scripts and styles to the top of the page's head.

    Args:
        page: The exhibit's HTML document.
        thumbnail: A calm copy for pictures: no animations, and no quote, snapshot or scroll scripts.
        check: The render check's copy: reports what the page did, and works on a copy of the saved data.
        exhibit_id: The exhibit, whose saved data the check, outline and snapshot copies start with.
        outline: A copy that lays the page out and reports what is on each slide or page.
        snapshot: A copy that draws for a picture, on the saved data.
        lib_base: The URL the chart, diagram and image libraries are loaded from (ending in "/"), set as
            window.__exhibitLibBase; without it a page that needs a library reports that it couldn't load.
        lang: The viewer's language for the item rail's labels ("en" or "zh"; others fall back to "en"). The
            outline's item names stay English: the agent reads them.

    Returns:
        The page with the scripts inserted.
    """
    # The render check opens the page with no viewer around it: saving then works on a copy of the saved data, so
    # only the page's own faults get reported. So do the pictures, which show the saved data.
    bridge = (_standalone_bridge(exhibit_id) if (check or outline or snapshot) and exhibit_id
              else _script("bridge.js"))
    scripts = _lib_base_script(lib_base) + _scrollbar_style() + (_script("check.js") if check else "") + bridge + (
        _script("calm.js") if thumbnail
        else _script("quote.js") + _lib_loader_script() + _script("snapshot.js") + _script("place.js"))
    if outline:  # the item rail's names for charts and diagrams (it adds no rail outside the viewer)
        scripts += _items_script() + _script("outline.js")
    elif not thumbnail and not check and has_items(page):
        scripts += _items_script(lang)
    scripts += _preset_scripts(page, thumbnail)
    return insert_in_head(page, scripts)


def picture_page(page: str, view: str, *, exhibit_id: str, lib_base: str) -> str:
    """A calm copy of the page for the gallery, in the exhibit's format: a freeform page in the Slides or Document
    format shows its first slide or page, as the viewer opens it (pages made from an old preset draw their own).

    Args:
        page: The exhibit's HTML document.
        view: The exhibit's format (exhibits.fixed_view): "page", "slides" or "document".
        exhibit_id: The exhibit, whose saved data the copy shows.
        lib_base: The URL the libraries are loaded from (see inject_bridge).
    """
    if view in ("slides", "document") and exhibits.page_kind(page) == "":
        page = insert_in_head(page, mold_scripts(view, view=True, thumbnail=True))
    return inject_bridge(page, thumbnail=True, snapshot=True, exhibit_id=exhibit_id, lib_base=lib_base)


def _edit_assets() -> str:
    """The viewer's edit script and styles (selecting, moving and typing in the page)."""
    return _style("edit", "edit.css") + _script("edit.js")


def prepare_page(page: str, view: str = "page", *, check: bool = False, outline: bool = False,
                 exhibit_id: str | None = None, lib_base: str = "", lang: str = "en", edit: bool = False) -> str:
    """The page as it is opened: laid out for a view, with the host's scripts added.

    Args:
        page: The exhibit's HTML document.
        view: "page", "slides" or "document". A freeform page is laid out as slides or document pages for the
            last two; pages made from an old preset are shown as they were made.
        check: The render check's copy (see inject_bridge).
        outline: The outline's copy: the page laid out in the view, reporting its slides or pages.
        exhibit_id: The exhibit, for the saved data of the check and outline copies.
        lib_base: The URL the libraries are loaded from (see inject_bridge).
        lang: The viewer's language (see inject_bridge).
        edit: The viewer's copy for editing: the page's elements are stamped with data-ex-id (see source.stamp) and
            the edit script and styles go first in the head, so the script's key handler runs before the slide
            deck's. Not for the check and outline copies, which never get them.

    Returns:
        The HTML to show or to open in a browser.
    """
    editing = edit and not check and not outline
    if editing:
        page = source.stamp(page)
    if view in ("slides", "document") and not check and exhibits.page_kind(page) == "":
        page = insert_in_head(page, mold_scripts(view, view=True))
    prepared = inject_bridge(page, check=check, exhibit_id=exhibit_id, outline=outline, lib_base=lib_base, lang=lang)
    return insert_in_head(prepared, _edit_assets()) if editing else prepared
