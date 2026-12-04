"""Exported files: an exhibit as a standalone HTML file, a PDF, Markdown, or a Markdown zip.

A standalone HTML file has everything it needs inside it (its saved data, the page kit, and the chart and diagram
libraries it uses), so it works offline when it is opened later. A PDF is that page printed by a headless Chromium-based
browser with its own print layout and no network access; a freeform page in the Slides or Document format is printed as
those slides or document pages. A document page can also be written as Markdown, with its charts as images. One chart or diagram of a page can
be exported alone, as HTML or PDF. Standard library only: no openjiuwen imports.
"""

from __future__ import annotations

import base64
import html as html_lib
import io
import re
import subprocess
import tempfile
import time
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from jiuwenswarm.common.exhibit import check, exhibits, kit

FORMATS = ("html", "pdf", "md", "md-zip")
MAX_ITEM_NAME_CHARS = 80
PDF_TIMEOUT = 90
PDF_SLIDES_WINDOW = "1280,900"  # a mold reads the page's layout before it moves blocks: lay it out at a desktop width
PDF_DOCUMENT_WINDOW = "816,1056"  # a Letter page in CSS pixels, so a page sized by the window lays out the same as on paper

# One chart, diagram or drawing of a page, as the item rail names it.
ITEM_ID_RE = re.compile(r"^(chart|diagram|drawing):[^\x00-\x1f<>]{1,120}$")

_MIME = {
    "html": "text/html; charset=utf-8",
    "pdf": "application/pdf",
    "md": "text/markdown; charset=utf-8",
    "md-zip": "application/zip",
}
_SUFFIX = {"html": ".html", "pdf": ".pdf", "md": ".md", "md-zip": ".zip"}


class ExportError(Exception):
    """An export that can't be made, with the error code the caller reports.

    Codes: invalid_params, no_browser, export_timeout and export_failed. A missing exhibit raises exhibits.ExhibitError.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Exported:
    """An exported file: its name, its MIME type and its bytes."""

    file_name: str
    mime_type: str
    data: bytes


def file_stem(title: str) -> str:
    """A file name for an exported exhibit, without its extension: the title without characters Windows doesn't allow."""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", title)
    return " ".join(name.split()).strip(" .")[:100] or "Exhibit"


# ---------------------------------------------------------------- standalone HTML


def standalone_html(page: str, exhibit_id: str, item: str | None = None) -> str:
    """A page as a file that works on its own, offline.

    Args:
        page: The exhibit's HTML document.
        exhibit_id: The exhibit, whose saved data is built in.
        item: One chart or diagram to show alone ("chart:sales"); None for the whole page.

    Returns:
        The HTML document. It says it is UTF-8: a file opened from a disk has no header to say so, and a browser reads
        only the first 1024 bytes for it, so it goes before the long guidance comments an old preset page opens with.
    """
    charset = '<meta charset="utf-8">'
    opening = re.match(r"\s*<!doctype[^>]*>", page, re.IGNORECASE)
    if opening:
        page = page[:opening.end()] + charset + page[opening.end():]
        charset = ""
    return kit.insert_in_head(page, charset + kit.standalone_scripts(page, exhibit_id, item))


# Markdown export for documents. The document preset is static HTML with known parts, so it's
# converted on the server: headings (sections numbered like on the page), paragraphs, lists,
# tables, Obsidian-style callouts, captions numbered like on the page, the memo head, meeting-notes
# actions as a checklist (ticked from saved data). Charts (inline SVG) become standalone SVG
# images: embedded as data URLs in the single .md file, or as files in images/ in the .zip.
_MD_SKIP_TAGS = {"script", "style", "template", "noscript", "head", "title", "meta", "link", "input", "button"}
_MD_VOID_TAGS = {"br", "hr", "img", "input", "meta", "link", "wbr", "source", "col", "area", "base", "embed", "param", "track"}
_MD_BLOCK_TAGS = {"p", "div", "section", "article", "main", "header", "footer", "aside", "nav", "figure", "figcaption",
                  "ul", "ol", "li", "table", "thead", "tbody", "tfoot", "tr", "blockquote", "pre", "hr", "dl", "dt", "dd",
                  "h1", "h2", "h3", "h4", "h5", "h6", "svg"}


class _MdNode:
    """One element of the small DOM the Markdown writer reads; text is held as plain strings among the children."""

    __slots__ = ("tag", "attrs", "children", "parent", "raw")

    def __init__(self, tag: str, attrs: dict[str, str], parent: "_MdNode | None") -> None:
        self.tag, self.attrs, self.children, self.parent, self.raw = tag, attrs, [], parent, ""

    def classes(self) -> set[str]:
        return set(self.attrs.get("class", "").split())

    def text(self) -> str:
        return "".join(c if isinstance(c, str) else c.text() for c in self.children)

    def find_all(self, test) -> list["_MdNode"]:
        found = []
        for c in self.children:
            if isinstance(c, _MdNode):
                if test(c):
                    found.append(c)
                found.extend(c.find_all(test))
        return found


def _md_tree(page: str) -> _MdNode:
    """A small DOM of the page. SVGs keep their original source (attribute case matters in SVG)."""
    line_starts = [0]
    for m in re.finditer("\n", page):
        line_starts.append(m.end())

    class Builder(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.root = _MdNode("#root", {}, None)
            self.node = self.root
            self.svg_start: list[tuple[_MdNode, int]] = []

        def where(self) -> int:
            line, col = self.getpos()
            return line_starts[line - 1] + col

        def handle_starttag(self, tag, attrs):
            node = _MdNode(tag, {k: v or "" for k, v in attrs}, self.node)
            self.node.children.append(node)
            if tag == "svg":
                self.svg_start.append((node, self.where()))
            if tag not in _MD_VOID_TAGS:
                self.node = node

        def handle_startendtag(self, tag, attrs):
            node = _MdNode(tag, {k: v or "" for k, v in attrs}, self.node)
            self.node.children.append(node)

        def handle_endtag(self, tag):
            if tag == "svg" and self.svg_start:
                node, start = self.svg_start.pop()
                end = page.find(">", self.where()) + 1
                node.raw = page[start:end]
            n = self.node
            while n is not None and n.tag != tag:
                n = n.parent
            if n is not None and n.parent is not None:
                self.node = n.parent

        def handle_data(self, data):
            self.node.children.append(data)

    builder = Builder()
    builder.feed(page)
    builder.close()
    return builder.root


def _md_escape(text: str) -> str:
    return re.sub(r"([\\`*_\[\]<>|])", r"\\\1", text)


def _svg_standalone(raw: str, page: str) -> str:
    """An inline chart SVG as a file that looks the same on its own: the page's chart styles, with the
    light theme's colors filled in, go inside it, and it gets a size from its viewBox."""
    css = re.sub(r"/\*.*?\*/", "", "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", page, re.S | re.I)), flags=re.S)
    variables: dict[str, str] = {}
    root = re.search(r"(?<![\w-]):root\s*\{([^}]*)\}", css)  # the first :root is the light theme
    if root:
        for name, value in re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", root.group(1)):
            variables[name] = value.strip()
    def resolve(value: str, depth: int = 0) -> str:
        if depth > 5:
            return value
        return re.sub(r"var\(\s*(--[\w-]+)\s*(?:,\s*([^)]*))?\)",
                      lambda m: resolve(variables.get(m.group(1), m.group(2) or ""), depth + 1), value)
    # Top-level rules only (drop @media and other at-rule blocks), and only ones for charts or SVG.
    flat, depth, start, skip = [], 0, 0, False
    for i, ch in enumerate(css):
        if ch == "{":
            if depth == 0:
                skip = css[start:i].strip().startswith("@")
                head_start = start
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                if not skip:
                    flat.append(css[head_start:i + 1])
                start = i + 1
        elif depth == 0 and ch == ";":
            start = i + 1
    rules = []
    for rule in flat:
        selector, _, body = rule.partition("{")
        if re.search(r"\.chart\b|\bsvg\b", selector):
            rules.append(selector.strip() + " {" + resolve(body.rstrip("}")) + "}")
    svg = raw
    open_tag = re.match(r"<svg\b[^>]*>", svg, re.I)
    if not open_tag:
        return svg
    tag = open_tag.group(0)
    new_tag = tag
    if "xmlns=" not in tag:
        new_tag = new_tag[:-1] + ' xmlns="http://www.w3.org/2000/svg">'
    box = re.search(r'viewBox="\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)\s*"', tag)
    if box and not re.search(r'\swidth="', tag):
        new_tag = new_tag[:-1] + f' width="{box.group(1)}" height="{box.group(2)}">'
    style = "<style>" + html_lib.escape(" ".join(rules), quote=False) + "</style>" if rules else ""
    return new_tag + style + svg[len(tag):]


class _MdWriter:
    """Turns a document page's DOM into Markdown, numbering sections, figures and tables as the page does."""

    def __init__(self, page: str, data: dict[str, Any], images: str) -> None:
        self.page, self.data, self.images = page, data, images
        self.files: dict[str, str] = {}
        self.fig = self.tab = self.sec = 0
        self.done = set(data.get("done") or []) if isinstance(data.get("done"), list) else set()

    # Inline content ---------------------------------------------------------
    def inline(self, node: _MdNode | str) -> str:
        if isinstance(node, str):
            return _md_escape(re.sub(r"\s+", " ", node))
        tag, cls = node.tag, node.classes()
        if tag in _MD_SKIP_TAGS or "no-print" in cls or "hidden" in node.attrs:
            return ""
        inner = "".join(self.inline(c) for c in node.children)
        if tag == "br":
            return "  \n"
        if tag in ("b", "strong"):
            return f"**{inner.strip()}**" if inner.strip() else ""
        if tag in ("i", "em"):
            return f"*{inner.strip()}*" if inner.strip() else ""
        if tag == "code":
            return "`" + node.text().replace("`", "'") + "`"
        if tag == "a":
            href = node.attrs.get("href", "")
            return f"[{inner.strip()}]({href})" if href and not href.startswith(("#", "javascript:")) else inner
        if tag == "img":
            src = node.attrs.get("src", "")
            return f"![{_md_escape(node.attrs.get('alt', ''))}]({src})" if src else ""
        if tag == "svg":
            return self.image(node, "")
        if "pill" in cls:
            return f"**{inner.strip()}**"
        if "person" in cls and "absent" in cls:
            return inner.strip() + " (absent)"
        return inner

    def text_of(self, node: _MdNode) -> str:
        return re.sub(r"[ \t]+", " ", "".join(self.inline(c) for c in node.children)).strip()

    def image(self, svg: _MdNode, caption: str) -> str:
        source = _svg_standalone(svg.raw or "", self.page)
        alt = _md_escape(svg.attrs.get("aria-label") or caption or "Chart")
        if self.images == "files":
            name = f"images/figure-{len(self.files) + 1}.svg"
            self.files[name] = source
            return f"![{alt}]({name})"
        return f"![{alt}](data:image/svg+xml;base64,{base64.b64encode(source.encode('utf-8')).decode('ascii')})"

    # Blocks -------------------------------------------------------------------
    def blocks(self, node: _MdNode) -> list[str]:
        out: list[str] = []
        run: list[str] = []  # inline content directly inside a block container
        def flush():
            text = re.sub(r"[ \t]+", " ", "".join(run)).strip()
            if text:
                out.append(text)
            run.clear()
        for child in node.children:
            if isinstance(child, str) or (child.tag not in _MD_BLOCK_TAGS and child.tag not in _MD_SKIP_TAGS):
                run.append(self.inline(child))
                continue
            flush()
            out.extend(self.block(child))
        flush()
        return out

    def block(self, node: _MdNode) -> list[str]:
        tag, cls = node.tag, node.classes()
        if tag in _MD_SKIP_TAGS or "no-print" in cls or "toc" in cls or "hidden" in node.attrs:
            return []
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(tag[1])
            text = self.text_of(node)
            parent = node.parent
            if (tag == "h2" and parent is not None and parent.tag == "section"
                    and parent.parent is not None and parent.parent.tag == "main"):
                self.sec += 1
                text = f"{self.sec}. {text}"
            return [("#" * level) + " " + text] if text else []
        if tag == "p":
            text = self.text_of(node)
            if not text:
                return []
            if "eyebrow" in cls or "kind" in cls:
                return [f"*{text}*"]
            if "decision" in cls:
                return [f"**Decision:** {text}"]
            return [text]
        if tag in ("ul", "ol"):
            if "meta" in cls or "people" in cls:
                items = [re.sub(r"\s+", " ", self.inline(li)).strip()
                         for li in node.children if isinstance(li, _MdNode) and li.tag == "li"]
                return [" · ".join(i for i in items if i)]
            return [self.list_md(node, 0)]
        if tag == "table":
            if "actions" in cls:
                return [self.actions_md(node)]
            return [self.table_md(node)]
        if tag == "figure":
            return self.figure_md(node)
        if tag == "svg":
            return [self.image(node, "")]
        if tag == "aside" and "callout" in cls or "callout" in cls:
            return [self.callout_md(node)]
        if tag == "blockquote":
            inner = "\n\n".join(self.blocks(node))
            return ["\n".join("> " + line if line else ">" for line in inner.split("\n"))]
        if tag == "hr":
            return ["---"]
        if tag == "pre":
            return ["```\n" + node.text().strip("\n") + "\n```"]
        if tag == "dl":
            lines, term = [], ""
            for c in node.children:
                if isinstance(c, _MdNode) and c.tag == "dt":
                    term = self.text_of(c)
                elif isinstance(c, _MdNode) and c.tag == "dd":
                    lines.append(f"**{term}:** {self.text_of(c)}" if term else self.text_of(c))
            return ["  \n".join(lines)] if lines else []
        if "stats" in cls:  # number tiles: one tight list
            return ["\n".join(line for c in node.children if isinstance(c, _MdNode) for line in self.block(c))]
        if "stat" in cls:
            parts = {k: "" for k in ("v", "k", "d")}
            for c in node.children:
                if isinstance(c, _MdNode):
                    for k in parts:
                        if k in c.classes():
                            parts[k] = self.text_of(c)
            line = f"**{parts['v']}** {parts['k']}".strip()
            return [f"- {line}" + (f" ({parts['d']})" if parts["d"] else "")]
        return self.blocks(node)

    def list_md(self, node: _MdNode, depth: int) -> str:
        lines = []
        number = int(node.attrs.get("start", "1") or 1) if node.attrs.get("start", "").isdigit() else 1
        for li in node.children:
            if not isinstance(li, _MdNode) or li.tag != "li":
                continue
            marker = f"{number}." if node.tag == "ol" else "-"
            number += 1
            text_parts, nested = [], []
            for c in li.children:
                if isinstance(c, _MdNode) and c.tag in ("ul", "ol"):
                    nested.append(self.list_md(c, depth + 1))
                elif isinstance(c, _MdNode) and c.tag in _MD_BLOCK_TAGS:
                    text_parts.append(" ".join(self.block(c)))
                else:
                    text_parts.append(self.inline(c))
            text = re.sub(r"\s+", " ", "".join(text_parts)).strip()
            lines.append("    " * depth + f"{marker} {text}")
            lines.extend(nested)
        return "\n".join(lines)

    def rows(self, table: _MdNode) -> tuple[list[list[str]], int]:
        """All rows, and how many of them are header rows."""
        rows, header = [], 0
        for tr in table.find_all(lambda n: n.tag == "tr"):
            cells = [self.text_of(c).replace("\n", " ").replace("|", "\\|")
                     for c in tr.children if isinstance(c, _MdNode) and c.tag in ("td", "th")]
            if tr.parent is not None and tr.parent.tag == "thead":
                header += 1
            if tr.parent is not None and tr.parent.tag == "tfoot":
                cells = [f"**{c}**" if c else c for c in cells]
            rows.append(cells)
        return rows, header

    def table_md(self, table: _MdNode) -> str:
        rows, header = self.rows(table)
        if not rows:
            return ""
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows]
        head = rows[0] if header else [""] * width
        body = rows[1:] if header else rows
        numeric = []
        for i in range(width):
            col = [r[i] for r in body if r[i]]
            numeric.append(bool(col) and all(re.fullmatch(r"\**[-+$€£¥]?[\d.,]+%?\s*\w{0,3}\**", v) for v in col))
        lines = ["| " + " | ".join(head) + " |", "| " + " | ".join("---:" if n else "---" for n in numeric) + " |"]
        lines += ["| " + " | ".join(r) + " |" for r in body]
        return "\n".join(lines)

    def actions_md(self, table: _MdNode) -> str:
        lines = []
        for tr in table.find_all(lambda n: n.tag == "tr" and n.parent is not None and n.parent.tag == "tbody"):
            cells = [self.text_of(c) for c in tr.children if isinstance(c, _MdNode) and c.tag == "td"]
            if len(cells) < 2:
                continue
            tick = "x" if tr.attrs.get("data-id") in self.done else " "
            rest = ", ".join(c for c in cells[2:] if c)
            lines.append(f"- [{tick}] {cells[1]}" + (f" ({rest})" if rest else ""))
        return "\n".join(lines)

    def figure_md(self, fig: _MdNode) -> list[str]:
        cls = fig.classes()
        caption_node = next((c for c in fig.children if isinstance(c, _MdNode) and c.tag == "figcaption"), None)
        caption = self.text_of(caption_node) if caption_node else ""
        if "fig" in cls:
            self.fig += 1
            caption = f"**Figure {self.fig}.** {caption}".strip()
        elif "tab" in cls:
            self.tab += 1
            caption = f"**Table {self.tab}.** {caption}".strip()
        out = []
        if "tab" in cls and caption:
            out.append(caption)
        for c in fig.children:
            if not isinstance(c, _MdNode) or c is caption_node:
                continue
            if c.tag == "svg":
                out.append(self.image(c, re.sub(r"\*\*[^*]*\*\*\s*", "", caption)))
            else:
                out.extend(self.block(c))
        if "tab" not in cls and caption:
            out.append(f"*{caption}*" if not caption.startswith("**") else caption)
        return out

    def callout_md(self, node: _MdNode) -> str:
        cls = node.classes()
        kind = "warning" if "warn" in cls else "success" if "ok" in cls else "note"
        label_node = next((c for c in node.children if isinstance(c, _MdNode) and "label" in c.classes()), None)
        label = self.text_of(label_node) if label_node else ""
        body_parts = []
        for c in node.children:
            if c is label_node:
                continue
            body_parts.extend(self.block(c) if isinstance(c, _MdNode) and c.tag in _MD_BLOCK_TAGS
                              else [self.inline(c).strip()] if (self.inline(c).strip()) else [])
        lines = [f"> [!{kind}]" + (f" {label}" if label else "")]
        for part in body_parts:
            lines.extend("> " + line if line else ">" for line in part.split("\n"))
        return "\n".join(lines)


def markdown(page: str, exhibit_id: str, images: str = "inline") -> tuple[str, dict[str, str]]:
    """A document page as Markdown.

    Args:
        page: The exhibit's HTML document.
        exhibit_id: The exhibit, whose saved data ticks the actions of meeting notes.
        images: "inline" puts the charts in the text as data URLs; "files" writes them as files in images/.

    Returns:
        The Markdown text and the image files by path (empty for inline images).
    """
    root = _md_tree(page)
    sheets = root.find_all(lambda n: "sheet" in n.classes())
    body = sheets[0] if sheets else (root.find_all(lambda n: n.tag == "body") or [root])[0]
    writer = _MdWriter(page, exhibits.read_data(exhibit_id), images)
    parts = [p for p in writer.blocks(body) if p.strip()]
    return "\n\n".join(parts).strip() + "\n", writer.files


def markdown_zip(stem: str, text: str, files: dict[str, str]) -> bytes:
    """A .zip with the Markdown file and its charts as SVG files in images/."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(stem + ".md", text)
        for path, content in files.items():
            archive.writestr(path, content)
    return buffer.getvalue()


# ---------------------------------------------------------------- PDF

# What a page printed to PDF is limited by while it renders: the page policy of the viewer with no library source (the
# libraries are inside the page), so no network request and no forms.
_PRINT_POLICY = f'<meta http-equiv="Content-Security-Policy" content="{kit.page_csp()}">'
# Paper mode from the start: kits draw their printed form (a diagram without its controls, at the page width), so a
# document's page breaks are measured on what is printed.
_PAPER = '<script>document.documentElement.classList.add("exhibit-paper")</script>'


def pdf(page: str, mold: str | None = None) -> bytes:
    """Print a standalone page to PDF in a headless browser.

    Args:
        page: The standalone HTML (see standalone_html).
        mold: "slides" or "document" to lay a freeform page out as a deck or as document pages; None to print the
            page as it is.

    Returns:
        The PDF.

    Raises:
        ExportError: no_browser when no Chromium-based browser is found, export_timeout when it takes longer than
            PDF_TIMEOUT seconds, export_failed when it can't be started or makes no PDF.
    """
    browser = check.find_browser()
    if browser is None:
        raise ExportError("no_browser", "No Edge or Chrome was found to make the PDF.")
    if mold:
        page = kit.insert_in_head(page, kit.mold_scripts(mold))
    page = kit.insert_in_head(page, '<meta charset="utf-8">' + _PRINT_POLICY + _PAPER)
    # The browser may still hold files in its profile when we're done, so cleanup is best effort.
    with tempfile.TemporaryDirectory(prefix="exhibit-pdf-", ignore_cleanup_errors=True) as work:
        folder = Path(work)
        source, target = folder / "page.html", folder / "page.pdf"
        source.write_text(page, encoding="utf-8")
        window = {"slides": PDF_SLIDES_WINDOW, "document": PDF_DOCUMENT_WINDOW}.get(mold or "")
        command = [
            browser, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
            "--disable-extensions", "--hide-scrollbars", "--no-pdf-header-footer", *check.QUIET_BROWSER,
            # No network, whatever the page does; the page is read from a file.
            "--host-resolver-rules=MAP * ~NOTFOUND",
            # let scripts finish (charts, fitting text; a mold waits for diagrams, then lays out) before printing
            f"--virtual-time-budget={10000 if mold else 5000}",
            *([f"--window-size={window}"] if window else []),
            f"--user-data-dir={folder / 'profile'}", f"--print-to-pdf={target}", source.as_uri(),
        ]
        deadline = time.monotonic() + PDF_TIMEOUT
        try:
            done = subprocess.run(
                command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=PDF_TIMEOUT, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), env=check.browser_env(browser),
            )
        except subprocess.TimeoutExpired:
            raise ExportError("export_timeout", "The browser took too long to make the PDF.") from None
        except OSError as exc:
            raise ExportError("export_failed", f"The browser couldn't be started: {exc}") from None
        failed = bool(getattr(done, "returncode", 0))
        # Edge's launcher hands the work to another process and returns at once, so wait for the finished file: a
        # PDF ends with %%EOF once it is completely written.
        while True:
            try:
                data = target.read_bytes() if target.is_file() else b""
            except OSError:  # still being written
                data = b""
            if data.startswith(b"%PDF") and b"%%EOF" in data[-1024:]:
                return data
            if failed:
                raise ExportError("export_failed", "The browser exited without making a PDF.")
            if time.monotonic() >= deadline:
                raise ExportError("export_timeout", "The browser didn't produce a PDF in time.")
            time.sleep(0.25)


# ---------------------------------------------------------------- the export

OFFERED = ("html", "md", "md-zip", "pdf", "png")


def offered_formats(kind: str, view: str) -> list[str]:
    """The formats the viewer's Export menu offers for a version shown in a view, as the plugin's viewer did.

    A freeform page in the Slides or Document format exports as a PDF of those slides or pages and nothing else (the
    format is fixed, so there's no page form to export). Otherwise: HTML always; Markdown for document pages; PDF for pages made from a
    preset with a print layout (document, slides, charts); PNG (a picture the page draws of itself) always.

    Args:
        kind: The version's kind: freeform, document, slides or charts.
        view: The view it is shown in: page, slides or document.

    Returns:
        Formats in menu order, from OFFERED.
    """
    if kind == "freeform" and view in ("slides", "document"):
        return ["pdf"]
    formats = ["html"]
    if kind == "document":
        formats += ["md", "md-zip"]
    if kind in ("document", "slides", "charts"):
        formats.append("pdf")
    return formats + ["png"]


def export(exhibit_id: str, fmt: str, *, version: int | None = None, view: str | None = None,
           item: str | None = None, item_name: str | None = None) -> Exported:
    """Export one version of an exhibit as a file.

    Args:
        exhibit_id: The exhibit.
        fmt: "html" (standalone page), "pdf", "md" (one Markdown file, charts embedded as data URLs) or "md-zip"
            (the Markdown file and its charts as SVG files in images/).
        version: The version (the latest by default).
        view: The exhibit's format (exhibits.fixed_view): "slides" or "document" lays a freeform page out as that for a
            PDF; it changes nothing for other formats, for pages made from a preset, or for a single item.
        item: One chart or diagram to export alone, by the item rail's id ("chart:sales"); HTML or PDF only.
        item_name: The item's name, added to the file name.

    Returns:
        The file.

    Raises:
        ExportError: invalid_params, no_browser, export_timeout or export_failed.
        ExhibitError: The exhibit or the version doesn't exist.
    """
    if fmt not in FORMATS:
        raise ExportError("invalid_params", "format must be html, pdf, md or md-zip")
    if item is not None:
        if fmt not in ("html", "pdf"):
            raise ExportError("invalid_params", "A chart or diagram exports as PDF or HTML.")
        if not ITEM_ID_RE.match(item):
            raise ExportError("invalid_params", "That isn't a chart or diagram on this page.")
    if view not in (None, "page", "slides", "document"):
        raise ExportError("invalid_params", "view must be page, slides or document")
    meta = exhibits.load_meta(exhibit_id)
    page, number = exhibits.exhibit_html(exhibit_id, version)
    if fmt in ("md", "md-zip") and exhibits.exhibit_kind(meta, number) != "document":
        raise ExportError("invalid_params", "Markdown is for document pages.")
    title = meta.get("title") or ""
    if item and item_name:
        title = f"{title} - {item_name}"
    stem = file_stem(title)
    if fmt in ("md", "md-zip"):
        text, files = markdown(page, exhibit_id, "files" if fmt == "md-zip" else "inline")
        data = text.encode("utf-8") if fmt == "md" else markdown_zip(stem, text, files)
    else:
        standalone = standalone_html(page, exhibit_id, item)
        if fmt == "html":
            data = standalone.encode("utf-8")
        else:
            mold = view if view in ("slides", "document") and not item and exhibits.page_kind(page) == "" else None
            data = pdf(standalone, mold)
            if mold == "slides":
                stem += " (slides)"
    return Exported(stem + _SUFFIX[fmt], _MIME[fmt], data)
