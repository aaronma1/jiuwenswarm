"""Notes for the model about a saved page: what the render check found, and what its source shows.

show returns these as its note text so the agent can fix the page before replying. Page rules (read-only tables of
numbers, built-in navigation, emojis in headings) stop show; everything else is advice. Standard library only: no
openjiuwen imports.
"""

from __future__ import annotations

import html as html_lib
import os
import re
import time
from html.parser import HTMLParser
from typing import Any

from jiuwenswarm.common.exhibit.kit import DIAGRAM_BLOCK
from jiuwenswarm.common.exhibit.exhibits import EDITS_HINT

CHECK_TEXT_LIMIT = 1500

class _BrowserStorageCheck(HTMLParser):
    """Look for browser storage calls in executable scripts and event handlers."""

    def __init__(self) -> None:
        super().__init__()
        self.script = False
        self.found = False

    def handle_starttag(self, tag: str, attrs: list) -> None:
        for name, value in attrs:
            if name.startswith("on") and value:
                self.check_script(value)
        if tag == "script":
            mime = (dict(attrs).get("type") or "").lower().split(";")[0].strip()
            self.script = mime in ("", "module", "text/javascript", "application/javascript")

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self.script = False

    def handle_data(self, data: str) -> None:
        if self.script:
            self.check_script(data)

    def check_script(self, script: str) -> None:
        if _STORAGE_ACCESS.search(_JS_LITERALS.sub(_mask_js_literal, script)):
            self.found = True


_JS_LITERALS = re.compile(r"""//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`""")
_STORAGE_ACCESS = re.compile(
    r"\b(?:localStorage|sessionStorage)\s*(?:\?\.|\.|\[)"
    r"""|\b(?:window|self|globalThis)\s*(?:\?\.\s*)?\[\s*['"`](?:localStorage|sessionStorage)['"`]\s*\]"""
)


def _mask_js_literal(match: re.Match[str]) -> str:
    """Keep literal property keys so bracket access survives masking of comments and example code."""
    token = match[0]
    if token[0] in "'\"`" and token[1:-1] in ("localStorage", "sessionStorage"):
        return token
    return " "


def uses_browser_storage(page: str) -> bool:
    """Whether authored scripts try to persist data in the viewer's sandboxed browser origin."""
    if "localStorage" not in page and "sessionStorage" not in page:
        return False
    parser = _BrowserStorageCheck()
    parser.feed(page)
    parser.close()
    return parser.found


# A page that loads its own chart library gets this note in the show result. Round 5 (2026-11-10): a
# store-sales page drew its line chart with d3, so it had no Edit data; d3 is on the list, and the note
# asks for the fix right away, like the table note.
CHART_LIBS = re.compile(
    r"<script[^>]+src=[\"'][^\"']*(chart\.js|chart\.umd|echarts|vega|plotly|apexcharts|highcharts|/d3@|/d3\.|/d3/|recharts|nvd3|c3\.)",
    re.I)
OWN_CHART_NOTE = (
    "This page loads its own chart library. Line, area, bar, pie, donut and scatter charts must use "
    "exhibit.chart(element, spec) (see the exhibit instructions): it adds hover details, zooming and theme colors, "
    "and only its charts can be edited from Edit data in the exhibit's top bar. If this page draws any of those "
    "with the library, fix it now, before you reply: redraw them with exhibit.chart, drop the library if nothing "
    "else needs it, and call show again with this exhibit_id and edits: [{old, new}] (the whole page only if "
    "most of it changes). Keep the library only for other kinds of visual (maps, networks and so on)."
)
# Diagrams (0.4.0): the agent writes Mermaid in <pre class="exhibit-diagram"> and Exhibit draws it.
# Pages that bring their own Mermaid get a note, and so do diagrams the kit can tell are wrong before
# drawing: no diagram type on the first line, or a Mermaid chart (data that belongs in exhibit.chart).
_OWN_MERMAID = re.compile(r"<script[^>]+src=[\"'][^\"']*mermaid|import\s+mermaid\b|from\s+[\"'][^\"']*mermaid|"
                          r"<(?:pre|div)\b[^>]*\bclass=[\"'](?:[^\"']*\s)?mermaid(?:\s[^\"']*)?[\"']", re.I)
_OWN_MERMAID_NOTE = (
    "This page loads or uses Mermaid itself. Exhibit draws Mermaid diagrams for you: put each diagram's Mermaid "
    "text in <pre class=\"exhibit-diagram\">...</pre> (see the exhibit instructions), with no Mermaid script or "
    "class=\"mermaid\". Exhibit then draws it in the page's colours, light and dark. Fix it now, "
    "before you reply: change the page " + EDITS_HINT + "."
)
_DIAGRAM_TYPES = {
    "flowchart", "graph", "sequencediagram", "classdiagram", "classdiagram-v2", "statediagram", "statediagram-v2",
    "erdiagram", "journey", "gantt", "pie", "quadrantchart", "requirementdiagram", "gitgraph", "c4context",
    "c4container", "c4component", "c4dynamic", "c4deployment", "mindmap", "timeline", "sankey", "sankey-beta",
    "xychart", "xychart-beta", "block", "block-beta", "packet", "packet-beta", "kanban", "architecture-beta",
    "radar-beta", "treemap", "treemap-beta", "venn-beta", "ishikawa-beta", "wardley-beta", "treeview-beta",
    "eventmodeling", "cynefin-beta", "railroad-beta", "railroad-ebnf-beta", "railroad-abnf-beta",
    "railroad-peg-beta", "swimlane-beta", "usecase-beta", "agentflow-beta",
}
# Mermaid's charts: numbers belong in exhibit.chart, where the user can edit them.
_MERMAID_CHARTS = {"pie", "xychart", "xychart-beta", "quadrantchart", "sankey", "sankey-beta", "radar-beta",
                   "treemap", "treemap-beta"}


def _diagram_sources(page: str) -> list[str]:
    """The Mermaid text of each exhibit-diagram block, as the kit reads it (tags other than <br> dropped)."""
    sources = []
    for match in DIAGRAM_BLOCK.finditer(page):
        text = re.sub(r"<br\s*/?>", "\x00", match.group(2), flags=re.I)
        text = html_lib.unescape(re.sub(r"<[^>]+>", "", text)).replace("\x00", "<br>")
        sources.append(text)
    return sources


def _diagram_type(source: str) -> str:
    """The diagram type a Mermaid text starts with ('' when there is none), skipping frontmatter and comments."""
    lines = source.splitlines()
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i < len(lines) and lines[i].strip() == "---":  # frontmatter
        i += 1
        while i < len(lines) and lines[i].strip() != "---":
            i += 1
        i += 1
    for line in lines[i:]:
        text = line.strip()
        if not text or text.startswith("%%"):
            continue
        return text.split()[0].rstrip(":").lower()
    return ""


# Colour variables a page draws with but never declares (0.4.2, Office perk satisfaction: an SVG drew with
# var(--fg) and var(--line) in a page with no :root block). Exhibit fills in the skill's light colours, but the
# page then can't follow dark mode, so the agent is told to declare them. Exhibit's own (--ex-*, --exhibit-*)
# and ones used with a fallback, var(--x, #333), are left out.
_VAR_USED_RE = re.compile(r"var\(\s*--([\w-]+)\s*\)")
_VAR_DECLARED_RE = re.compile(r"--([\w-]+)\s*:")


def undeclared_colors_note(page: str) -> str | None:
    """A note for show about CSS colour variables the page uses but never declares, or None."""
    declared = set(_VAR_DECLARED_RE.findall(page))
    missing = sorted({n for n in _VAR_USED_RE.findall(page) if n not in declared and not n.startswith(("ex-", "exhibit-"))})
    if not missing:
        return None
    names = ", ".join(f"--{n}" for n in missing[:6]) + (" …" if len(missing) > 6 else "")
    return (f"The page uses CSS variables it never declares ({names}). Exhibit fills in its light colours for the "
            "ones in the exhibit instructions, so the page can't follow dark mode, and any others draw nothing. Declare "
            "them in a :root block with a dark variant (see \"Follow the user's system theme\" in the exhibit "
            "instructions) " + EDITS_HINT + ".")


def diagram_note(page: str) -> str | None:
    """A note for show about the page's diagrams, or None when they look right."""
    if _OWN_MERMAID.search(page):
        return _OWN_MERMAID_NOTE
    problems, charts = [], []
    for n, source in enumerate(_diagram_sources(page), 1):
        kind = _diagram_type(source)
        if kind in _MERMAID_CHARTS:
            charts.append(f"diagram {n} ({kind})")
        elif kind not in _DIAGRAM_TYPES:
            beta = f"{kind}-beta"
            hint = f' Did you mean "{beta}"? Newer diagram types end in -beta.' if beta in _DIAGRAM_TYPES else ""
            problems.append(f'diagram {n} starts with "{kind or "(nothing)"}", which isn\'t a Mermaid diagram type.{hint}')
    if charts:
        return (f"{', '.join(charts).capitalize()} is a chart made with Mermaid. Numbers belong in exhibit.chart "
                "(see the exhibit instructions), where the user can edit them from Edit data. Fix it now, before you "
                "reply: replace it with exhibit.chart and call show again with this exhibit_id and edits.")
    if problems:
        return ("A diagram can't be drawn: " + " ".join(problems) + " The first line of each exhibit-diagram block "
                "must be the diagram type, such as flowchart LR, sequenceDiagram, stateDiagram-v2 or erDiagram. Fix "
                "it now and call show again with this exhibit_id and edits.")
    # Kit round 1 (2026-11-11): no flowchart or state diagram got %% step lines, so they were static.
    stepless = [f"diagram {n}" for n, source in enumerate(_diagram_sources(page), 1)
                if _diagram_type(source) in _STEPPED_BY_HAND and not _STEP_LINE.search(source)]
    if stepless:
        return (f"{', '.join(stepless).capitalize()} has no step-through. If it shows an order (the steps of a "
                "process, state changes, a request moving through systems), add %% step lines (see the exhibit "
                "instructions) and call show again with this exhibit_id and edits. If it only shows structure, add "
                "\"%% steps: off\" next time and leave this one.")
    return None


_STEPPED_BY_HAND = {"flowchart", "graph", "statediagram", "statediagram-v2"}
_STEP_LINE = re.compile(r"^\s*%%\s*steps?\b", re.M | re.I)


# A chart-kit page that also builds its own table. Round 3 of the
# chart bake-off: half the pages added a read-only copy of the chart's data. From round 4 the note asks
# for the fix right away (the user's call): "fix when you next change it" left 2 of 10 in place.
OWN_TABLE = re.compile(r"<table\b|createElement\(\s*[\"']table", re.I)
OWN_TABLE_NOTE = ("This page has a table of its own next to exhibit.chart. Unless the user asked for a table, or a table "
                   "is the only way to show this data, remove it: the chart shows the data, and the Edit data button in "
                   "the exhibit's top bar edits it. A table that stays needs editable cells. Fix it now, before "
                   "you reply: change the page " + EDITS_HINT + ". If the user asked for this table, leave it and say nothing.")



def check_note(report: dict) -> str | None:
    """The show note for what the render check found, or None when the page drew cleanly."""
    problems = []
    for n, d in enumerate(report.get("diagrams") or [], 1):
        if d.get("state") == "failed":
            problems.append(f"Diagram {n} couldn't be drawn. Mermaid says: {d.get('error', '').strip()}")
        elif d.get("state") == "empty":
            problems.append(f"Diagram {n} came out empty.")
    for d in report.get("small") or []:
        problems.append(f"{d.get('name', 'A drawing')} has text drawn at {d.get('px')} px in a 1280 px wide window, "
                        "too small to read. Make it larger: fewer things side by side (a top-to-bottom layout), "
                        "shorter labels, or a bigger font.")
    for d in report.get("views") or []:
        where = [f"{label} view ({d.get(key)} px)" for key, label in (("slides", "Slides"), ("document", "Document"))
                 if isinstance(d.get(key), (int, float)) and d[key] < 8]
        if where:
            problems.append(f"{d.get('name', 'A diagram')} is too big to read in the {' and the '.join(where)}, even "
                            "turned the other way: its labels shrink below 8 px to fit a slide or a page. Split it "
                            "into smaller diagrams (a slide holds about 5 boxes in a row, or 4 in a column), "
                            "or shorten its labels.")
    problems += [f"Script error: {e}" for e in report.get("errors") or []]
    if not problems:
        return None
    return ("The page was opened in a browser after saving, and it has problems the user will see:\n- "
            + "\n- ".join(problems[:8])
            + "\nFix them now, before you reply: change the page " + EDITS_HINT + ".")




def _quote_list(items: list, limit: int = 3) -> str:
    shown = [f"“{str(t).strip()}…”" if len(str(t)) >= 40 else f"“{str(t).strip()}”" for t in items[:limit]]
    more = len(items) - len(shown)
    return ", ".join(shown) + (f" and {more} more" if more > 0 else "")


def page_rules(report: dict, kind: str) -> list[str]:
    """Page-rule breaks the render check found that stop show (nothing is saved). Read-only tables and
    the page's own navigation count on freeform pages only: documents print their tables, and their
    table of contents comes from the preset. Emojis in headings and labels count everywhere."""
    found = report.get("layout") or {}
    problems = []
    if kind == "freeform":
        tables = found.get("tables") or []
        if tables:
            problems.append(
                f"{len(tables)} read-only table{'s' if len(tables) > 1 else ''} of numbers ({_quote_list(tables)}). "
                "Show numbers as charts with exhibit.chart, picking the type from what the reader compares (see "
                "\"Choosing the form\" in the exhibit instructions); the user edits a chart's data from Edit data. "
                "Only a table the user asked for stays, and its cells must be editable.")
        nav = found.get("nav") or []
        if nav:
            problems.append(
                f"Navigation built into the page ({_quote_list(nav)}): a bar or menu that stays on screen or jumps "
                "between sections. Exhibit adds page-wide navigation itself; remove it, and let headings and "
                "plain scrolling do the job.")
    emoji = found.get("emoji") or []
    if emoji:
        problems.append(f"Emojis in headings, buttons or labels ({_quote_list(emoji)}). Remove them and use words, "
                        "unless the user asked for emojis.")
    return problems



# Freeform page width: the rounded average of recent freeform pages' content columns (800-1152 px, mean
# about 934, measured 2026-11-13), and the Slides view's canvas width.
_MAX_COLUMN = 960


def layout_note(report: dict, kind: str) -> str | None:
    """Advice that doesn't stop show: prose put in boxes and over-wide pages (freeform pages), value axes with no name, score
    bars standing alone, and charts under a heading that
    repeats their title (every format)."""
    found = report.get("layout") or {}
    notes = []
    boxes = found.get("boxes") or [] if kind == "freeform" else []
    if boxes:
        notes.append(
            f"{len(boxes)} block{'s' if len(boxes) > 1 else ''} of text {'are' if len(boxes) > 1 else 'is'} drawn in a "
            f"box or card ({_quote_list(boxes)}). Explanation reads best as plain paragraphs under headings; keep "
            "boxes for things the reader uses or looks at (a widget, a chart). Unbox it next time you change the "
            "page, unless the box marks something the reader must not miss.")
    column = found.get("column") or 0
    if kind == "freeform" and column > _MAX_COLUMN + 80:
        notes.append(
            f"The page's content runs {column} px wide in a {found.get('window') or 1280} px window. Long lines are "
            f"hard to read: keep freeform pages to one centered column, max-width {_MAX_COLUMN}px with margin 0 auto "
            "(see \"Page width\" in the exhibit instructions), and call show again with this exhibit_id and edits.")
    titles = found.get("titles") or []
    if titles:
        notes.append(
            f"The heading right above {_quote_list(titles)} repeats the chart's own title, so it shows twice. The kit "
            "draws the chart's title: remove the heading (or the chart's title) and call show again with this exhibit_id and edits.")
    unnamed = found.get("unnamed") or []
    if unnamed:
        notes.append(
            f"The value axis of {_quote_list(unnamed)} has no name, so the reader can't tell what the numbers are. Add "
            "yLabel with the measure and its unit (\"Facts found (of 72)\", \"Seconds per question\"), and better: "
            "\"higher\" or \"lower\" when one direction is clearly better, then call show again with this exhibit_id and edits.")
    restyled = found.get("restyled") or []
    if restyled:
        notes.append(
            f"The page's own CSS restyles Exhibit's page parts ({', '.join(restyled)}). Exhibit already styles them, "
            "so the page looks like every other exhibit. Unless the user asked for a different look, delete those "
            "rules (and any blanket reset such as * { padding: 0 }) and call show again with this exhibit_id and edits.")
    numbered = found.get("selfNumbered") or []
    if numbered:
        notes.append(
            f"Reference items start with their own number ({_quote_list(numbered)}), but ex-refs already numbers "
            "them, so they read \"1. 1. …\". Write the items without a leading number (for a file named \"1. Notes.md\", "
            "write its name without the \"1.\") and call show again with this exhibit_id and edits.")
    lone = found.get("lone") or []
    if lone:
        notes.append(
            f"A score bar stands alone ({_quote_list(lone)}). Score bars compare items on one scale, so they come in "
            "groups of two or more rows; a single number belongs in the text or a stat tile. Fix it and call show "
            "again with this exhibit_id and edits.")
    return "\n\n".join(notes) or None



# Lost text after a refusal (0.4.0, capstone rerun): fixing a refused page, the agent ran
# sed -i '168,200d' "to test", deleted 33 lines of its own page and showed the rest. show now remembers
# the text of a refused page, under every name the next attempt may use (the exhibit's id, the file,
# the title), and says which passages of prose are gone from the version that follows.
_REFUSED_TTL = 3600
_refused: dict[str, tuple[float, str]] = {}


def attempt_keys(inputs: dict[str, Any], exhibit_id: str | None) -> list[str]:
    keys = []
    if exhibit_id:
        keys.append("id:" + exhibit_id)
    if isinstance(inputs.get("html_file"), str) and inputs["html_file"].strip():
        keys.append("file:" + os.path.normcase(os.path.abspath(inputs["html_file"].strip())))
    if isinstance(inputs.get("title"), str) and inputs["title"].strip():
        keys.append("title:" + inputs["title"].strip().lower())
    return keys


def remember_refused(keys: list[str], report: dict | None) -> None:
    now = time.time()
    for key in [k for k, (at, _) in _refused.items() if now - at > _REFUSED_TTL]:
        _refused.pop(key, None)
    text = str((report or {}).get("text") or "")
    for key in keys:
        _refused[key] = (now, text)


def lost_text_note(keys: list[str], report: dict) -> str | None:
    """Passages of prose that were on the refused attempt and are gone from this one, as a note."""
    earlier = None
    for key in keys:
        found = _refused.pop(key, None)
        if found and time.time() - found[0] <= _REFUSED_TTL and earlier is None:
            earlier = found[1]
    if not earlier:
        return None
    now = re.sub(r"\s+", " ", str(report.get("text") or ""))
    gone = [line.strip() for line in earlier.splitlines()
            if len(line.strip()) >= 60 and "\t" not in line and re.sub(r"\s+", " ", line.strip()) not in now]
    if len(gone) < 2:
        return None
    return (f"{len(gone)} passages of text that were on the page show refused are gone from this version, such as "
            f"{_quote_list([g[:60] for g in gone], 2)}. Fixing a page rule shouldn't remove other content. If you didn't "
            "mean to cut them, put them back (read with include_html to see what's left) and call show again with this exhibit_id and edits.")


def page_text(report: dict) -> str:
    """The page's visible text as drawn, with blank lines squeezed, cut to a readable length."""
    lines = [line.strip() for line in str(report.get("text") or "").splitlines()]
    text = "\n".join(line for line in lines if line)
    return text if len(text) <= CHECK_TEXT_LIMIT else text[:CHECK_TEXT_LIMIT].rstrip() + " …"
