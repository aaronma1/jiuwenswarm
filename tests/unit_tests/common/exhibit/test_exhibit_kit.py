"""Tests for the Exhibit page kit: what is added to a page, the libraries it loads, and the policy it runs under."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from jiuwenswarm.common.exhibit import exhibits, kit, locate, source

LEGACY_PRESETS = Path(__file__).resolve().parent / "fixtures" / "legacy-presets"
CHARTED = '<html><head></head><body><div id="c"></div><script>exhibit.chart("#c", {type: "line"})</script></body></html>'
DIAGRAM = '<html><head></head><body><pre class="exhibit-diagram">flowchart LR\n A --> B\n %% steps: off</pre></body></html>'
PLAIN = "<html><head><title>x</title></head><body><p>Hello</p></body></html>"


@pytest.fixture(name="root")
def _root(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "exhibits"
    monkeypatch.setattr(locate, "exhibits_root", lambda: folder)
    return folder


def _script_blocks(page: str) -> list[str]:
    return re.findall(r"<script>(.*?)</script>", page, re.S)


# ---------------------------------------------------------------- the libraries and the resource files


def test_the_vendored_libraries_match_libs_json():
    libs = json.loads((kit.LIB_DIR / "LIBS.json").read_text(encoding="utf-8"))
    assert set(libs) == {"echarts", "mermaid", "html-to-image"}
    for name, lib in libs.items():
        data = (kit.LIB_DIR / lib["file"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == lib["sha256"], name
        assert len(data) == lib["size"], name
        assert lib["version"] in lib["file"], name
        assert lib["source"].startswith("https://cdn.jsdelivr.net/npm/"), name
        assert lib["license"] in ("Apache-2.0", "MIT"), name
    assert libs["echarts"]["version"] == "5.5.1"
    assert libs["mermaid"]["version"] == "12.3.0"
    assert libs["html-to-image"]["version"] == "1.11.11"
    assert kit.libraries() == libs


def test_every_kit_file_is_a_script_or_style_body_and_none_is_missing():
    names = {path.name for path in kit.KIT_DIR.iterdir()}
    expected = {
        "lib-loader.js", "bridge.js", "standalone-bridge.js", "calm.js", "quote.js", "place.js", "chart-kit.js",
        "diagram-kit.js", "check.js", "outline.js", "slides.js", "document.js", "charts.js", "snapshot.js", "items.js",
        "mold-blocks.js", "mold-slides.js", "mold-document.js", "thumbs.js", "item-only.js",
        "scrollbar.css", "font.css", "parts.css", "mold-slides.css", "mold-document.css", "edit.js", "edit.css",
    }
    assert names == expected
    for name in names:
        text = (kit.KIT_DIR / name).read_bytes().decode("utf-8")
        assert text.strip(), name
        assert "<script>" not in text.lower(), name  # the tags are added by kit.py
        assert "</script" not in text.lower(), name
        if name.endswith(".css"):
            assert "</style" not in text.lower(), name


def test_scripts_are_whole_blocks_with_every_placeholder_filled():
    thumbs = kit.inject_bridge(CHARTED + DIAGRAM + (LEGACY_PRESETS / "slides.html").read_text(encoding="utf-8"), thumbnail=True)
    pages = [
        kit.inject_bridge(CHARTED + DIAGRAM + '<div class="ex-callout">x</div>'),
        thumbs,
        kit.inject_bridge((LEGACY_PRESETS / "slides.html").read_text(encoding="utf-8")),
        kit.inject_bridge((LEGACY_PRESETS / "document.html").read_text(encoding="utf-8")),
        kit.inject_bridge((LEGACY_PRESETS / "charts.html").read_text(encoding="utf-8")),
        kit.prepare_page(PLAIN, "slides"),
        kit.prepare_page(PLAIN, "document"),
        kit.prepare_page(PLAIN, "slides", edit=True),
    ]
    for page in pages:
        for block in _script_blocks(page):
            assert "</script" not in block
        for placeholder in ("__LIBS__", "__PALETTE__", "__LOOK__", "__LAYOUT__", "__THUMB__", "__ICONS__", "__DATA__",
                            "__SKILL_COLORS__", "HEXAGON", "__LABELS__"):
            assert placeholder not in page, placeholder


def test_the_library_loader_reads_its_base_url_and_has_no_cdn_fallback():
    script = kit._lib_loader_script()  # pylint: disable=protected-access
    assert "window.__exhibitLibBase" in script
    assert "127.0.0.1" not in script and "localhost" not in script
    assert "cdn" not in script.lower() and "jsdelivr" not in script
    assert "https://" not in script
    libs = json.loads(re.search(r"const LIBS = (\{.*?\});", script).group(1))
    assert libs == {name: {"file": lib["file"]} for name, lib in kit.libraries().items()}
    # Without a base there is nothing to load from, and the kits report that the library couldn't be loaded.
    assert 'Promise.reject(new Error("no library location"))' in script


def test_the_library_base_is_set_before_any_kit_runs():
    page = kit.inject_bridge(CHARTED, lib_base="file:///opt/exhibit/lib/")
    assert 'window.__exhibitLibBase = "file:///opt/exhibit/lib/";' in page
    assert page.index("window.__exhibitLibBase") < page.index("window.exhibit = {") < page.index("host.chart = ")
    assert page.index("window.__exhibitLibBase") < page.index("window.__exhibitLoad = ")
    # A base can't close the script around it.
    hostile = kit.inject_bridge(PLAIN, lib_base='</script><b>"')
    assert "</script><b>" not in hostile
    assert 'window.__exhibitLibBase = ""' in kit.inject_bridge(PLAIN)


def test_the_page_policy_allows_no_cdn_and_no_network():
    policy = kit.page_csp()
    for cdn in ("cdnjs", "jsdelivr", "unpkg", "googleapis", "gstatic", "https:", "http:"):
        assert cdn not in policy
    directives = dict(part.split(" ", 1) for part in policy.split("; "))
    assert directives["default-src"] == "'none'"
    assert directives["script-src"] == "'unsafe-inline' 'unsafe-eval'"
    assert directives["connect-src"] == "'none'"
    assert directives["img-src"] == "data: blob:"
    assert directives["font-src"] == "data:"
    assert "sandbox" not in policy  # the sandbox goes on the iframe; a meta tag ignores the directive
    assert kit.FRAME_SANDBOX == "allow-scripts allow-popups"
    with_base = kit.page_csp("http://127.0.0.1:8000")
    assert "script-src 'unsafe-inline' 'unsafe-eval' http://127.0.0.1:8000;" in with_base
    assert "style-src 'unsafe-inline' http://127.0.0.1:8000;" in with_base
    assert "file:" in kit.page_csp("file:")


def test_the_kit_files_do_not_name_a_cdn_or_a_local_server():
    for path in kit.KIT_DIR.iterdir():
        text = path.read_text(encoding="utf-8")
        assert "cdn.jsdelivr" not in text and "cdnjs" not in text and "unpkg.com" not in text, path.name
        assert "127.0.0.1" not in text, path.name


# ---------------------------------------------------------------- which kit a page gets


def test_chart_kit_is_added_only_to_pages_that_use_it():
    page = kit.inject_bridge(CHARTED)
    assert "host.chart = " in page
    assert page.index("window.exhibit = {") < page.index("host.chart = ")  # after the bridge
    assert "host.chart = " not in kit.inject_bridge(PLAIN)
    thumb = kit.inject_bridge(CHARTED, thumbnail=True)  # pictures draw it calmly
    assert thumb.index("window.__exhibitCalm = true") < thumb.index("host.chart = ")
    assert kit.uses_chart_kit(CHARTED) and not kit.uses_chart_kit(PLAIN)
    # Two blocks: the library loader, then the kit.
    assert page.index("window.__exhibitLoad = ") < page.index("host.chart = ")


def test_chart_kit_keeps_the_interactions_and_editing_hooks():
    script = kit._text("chart-kit.js")  # pylint: disable=protected-access
    for setting in ('focus: "series"', 'trigger: "item"', "p.percent", "dataZoom", 'renderer: "svg"',
                    "aria: { enabled: true }", "spec.options", "prefers-color-scheme"):
        assert setting in script
    for setting in ("try { toTable(spec); editable = true; }", '"chart-data:"', "host.set(entry.key, { ...entry.table, base: entry.base })",
                    "host.remove(entry.key)", 'channel: "exhibit-charts"', '"exhibit-chart-edit"', '"exhibit-chart-reset"',
                    "notify(entry.spec.onChange, plainData(entry.table))",
                    "const inViewer = parent !== window && !window.__exhibitCalm;"):
        assert setting in script
    assert "EDIT_LIMIT" not in script
    # A repeat call replaces the chart; the onChange hook runs at load; series colours by name; options merge by position.
    for setting in ("live.set(el, ticket)", "if (!current()) return null;", "c.inst.dispose()", "echarts.getInstanceByDom(el)",
                    "if (!nested) notify(spec.onChange, data());", "const nested = changing > 0;",
                    "return [...b.map((item, i) => merge(a[i], item)), ...a.slice(b.length)];",
                    "its options replaced the chart's data", "const horizontal = lying(spec, el);",
                    "if (spec.horizontal !== undefined) return !!spec.horizontal;"):
        assert setting in script
    assert 'window.__exhibitLoad("echarts", () => window.echarts)' in script


def test_diagram_kit_only_on_pages_with_diagrams():
    drawn = kit.inject_bridge(DIAGRAM)
    assert 'LOOK = "neo", LAYOUT = "elk"' in drawn
    assert 'window.__exhibitLoad("mermaid"' in drawn
    assert '"look", "layout"' in drawn  # a diagram's own settings can't change the look
    assert "exhibit-diagram-box" not in kit.inject_bridge(PLAIN)
    assert kit.uses_diagram_kit(DIAGRAM) and not kit.uses_diagram_kit(PLAIN)
    assert kit.uses_diagram_kit("<pre data-x='1' class=\"a exhibit-diagram\">x</pre>")
    script = kit._diagram_kit_script()  # pylint: disable=protected-access
    for part in ('addEventListener("pointerover"', "%% step A, A->B: caption", "%% detail A: text", "%% steps: off",
                 'role.startsWith("sequence")', "host.diagram = ", "exhibit-diagram-print", "prefers-reduced-motion",
                 "pre.exhibit-diagram{display:none!important}", "const MIN_TEXT = 11;"):
        assert part in script, part
    assert json.dumps(kit.PALETTE) in script


def test_the_diagram_look_comes_from_the_environment_and_changes_the_page_version(monkeypatch):
    neo_version = kit.page_version()
    assert neo_version.endswith("-neo")
    monkeypatch.setenv("EXHIBIT_DIAGRAM_LOOK", "classic")
    assert 'LOOK = "classic", LAYOUT = "dagre"' in kit._diagram_kit_script()  # pylint: disable=protected-access
    assert kit.page_version() == kit.build_id() + "-classic" != neo_version
    monkeypatch.setenv("EXHIBIT_DIAGRAM_LOOK", "anything else")
    assert kit.diagram_look() == "neo"
    assert len(kit.build_id()) == 12


def test_page_parts_are_added_when_used_and_page_css_can_win():
    assert kit.uses_page_parts('<aside class="ex-callout">x</aside>')
    assert kit.uses_page_parts("<span class='note ex-tag ex-warn'>x</span>")
    assert not kit.uses_page_parts('<div class="flex-row index-card">x</div>')
    page = kit.inject_bridge('<html><head><style>body{font-family:Georgia}</style></head><body><p class="ex-tag">x</p></body></html>')
    assert 'data-exhibit-kit="parts"' in page
    assert 'data-exhibit-kit="parts"' not in kit.inject_bridge(PLAIN)
    # Plain class rules at the top of the head: the page's own come later and win.
    assert page.index('data-exhibit-kit="parts"') < page.index("font-family:Georgia")
    parts = kit._parts_style()  # pylint: disable=protected-access
    assert "@layer" not in parts and "!important" not in parts
    assert "mask:url(" in parts or "-webkit-mask:url(" in parts  # the hexagon is filled in


def test_every_page_gets_a_default_font_and_the_skill_colours_at_zero_specificity():
    page = kit.inject_bridge("<html><head><style>body{font-family:Georgia}</style></head><body><p>x</p></body></html>")
    assert 'data-exhibit-kit="font"' in page
    assert page.index('data-exhibit-kit="font"') < page.index("font-family:Georgia")
    assert ":where(html){font-family:system-ui" in page
    assert ":where(:root){--bg:#ffffff;--fg:#1d1d1b" in page
    assert ":where(:root){" + kit.SKILL_COLORS + "}</style>" in page
    assert '<style data-exhibit-kit="scrollbar">::-webkit-scrollbar{width:10px' in page


def test_item_rail_on_freeform_pages_with_kit_charts_or_diagrams():
    charted = kit.inject_bridge(CHARTED)
    assert "window.__exhibitItems = () =>" in charted
    assert 'host.attachShadow({ mode: "closed" })' in charted
    assert 'channel: "exhibit-item-action"' in charted
    assert "window.__exhibitItems = () =>" in kit.inject_bridge(DIAGRAM)
    assert "window.__exhibitItems = () =>" not in kit.inject_bridge(PLAIN)
    assert "window.__exhibitItems = () =>" not in kit.inject_bridge(CHARTED, thumbnail=True)
    assert "window.__exhibitItems = () =>" not in kit.inject_bridge(CHARTED, check=True, exhibit_id=None)
    # Callouts, panels and code blocks get a Copy button.
    for html in ('<aside class="ex-callout ex-warn"><p>x</p></aside>', "<div class='ex-panel'><h4>x</h4></div>", "<pre><code>x</code></pre>"):
        assert kit.has_items(html), html
    assert not kit.has_items('<p class="ex-tag">x</p><div class="ex-callouts">x</div>')
    # A preset page keeps the top bar as it was.
    assert not kit.has_items((LEGACY_PRESETS / "slides.html").read_text(encoding="utf-8") + "<pre>x</pre>")
    # The rail makes room in a narrow window.
    assert 'html[data-exhibit-rail-room]{padding-right:" + GUTTER + "px!important}' in kit._text("items.js")  # pylint: disable=protected-access


def test_the_pages_own_drawings_are_items_too():
    assert kit.has_items('<svg viewBox="0 0 400 300"></svg>')
    assert kit.has_items("<script>document.body.append(document.createElement('canvas'))</script>")
    assert kit.has_items("<script>document.createElementNS('http://www.w3.org/2000/svg', 'svg')</script>")
    assert kit.has_items('<script type="module">import * as THREE from "three";</script>')
    assert kit.has_items('<script src="https://example.com/d3.min.js"></script>')
    assert not kit.has_items("<p>Just text</p>")


def test_old_preset_pages_get_their_own_scripts():
    deck = kit.inject_bridge((LEGACY_PRESETS / "slides.html").read_text(encoding="utf-8"))
    doc = kit.inject_bridge((LEGACY_PRESETS / "document.html").read_text(encoding="utf-8"))
    charts = kit.inject_bridge((LEGACY_PRESETS / "charts.html").read_text(encoding="utf-8"))
    plain = kit.inject_bridge(PLAIN)
    assert "const standalone = parent === window, thumbnail = false" in deck
    assert "thumbnail = true" in kit.inject_bridge((LEGACY_PRESETS / "slides.html").read_text(encoding="utf-8"), thumbnail=True)
    assert "const W = 816, H = 1056" in doc
    for page in (deck, doc):
        assert 'channel: "exhibit-pages"' in page
    assert "exhibit-pages" not in plain
    assert "host.chart = " in charts  # an old charts page is drawn from its data block by the chart kit
    # The scripts land in the real <head>, not in the preset's guidance comment (which mentions <header>).
    for page in (deck, doc):
        assert page.index("window.exhibit = {") > page.index("-->")


def test_the_viewer_and_the_check_get_different_bridges(root):
    meta, _ = exhibits.save_version("T", "<p>x</p>")
    exhibits.apply_data_op(meta["id"], {"op": "set", "key": "streak", "value": 5})
    exhibits.apply_data_op(meta["id"], {"op": "set", "key": "html", "value": "</script><b>" + chr(0x2028)})
    viewer = kit.inject_bridge(PLAIN, exhibit_id=meta["id"])
    checked = kit.inject_bridge(PLAIN, check=True, exhibit_id=meta["id"])
    assert '"exhibit-print"' in viewer and 'const values = ' not in viewer
    assert 'const values = {"streak": 5' in checked  # the saved data, as a copy
    assert '"exhibit-print"' not in checked
    assert 'id = "exhibit-check"' in checked and 'id = "exhibit-check"' not in viewer
    assert "</script><b>" not in checked  # the saved data can't close the script
    assert chr(0x2028) not in checked  # nor break a JavaScript line
    outlined = kit.inject_bridge(PLAIN, outline=True, exhibit_id=meta["id"])
    assert 'const values = {"streak": 5' in outlined and 'id = "exhibit-outline"' in outlined
    # Without an exhibit there is no data to copy, so the check falls back to the viewer's bridge.
    assert 'const values = ' not in kit.inject_bridge(PLAIN, check=True)


def test_the_viewer_gets_quote_snapshot_and_place_scripts_and_a_thumbnail_does_not():
    page = kit.inject_bridge(PLAIN)
    assert "window.__exhibitWhere = (el, top) =>" in page
    assert 'channel: "exhibit-scroll"' in page
    assert 'window.__exhibitLoad("html-to-image"' in page
    thumb = kit.inject_bridge(PLAIN, thumbnail=True)
    assert "window.__exhibitCalm = true" in thumb
    assert "window.__exhibitWhere" not in thumb and "exhibit-scroll" not in thumb


# ---------------------------------------------------------------- the edit copy


def test_the_edit_copy_is_stamped_and_gets_the_edit_script_and_styles_first_in_the_head():
    page = kit.prepare_page(PLAIN, "page", edit=True)
    assert '<p data-ex-id="5" data-ex-text>Hello</p>' in page
    head = page[page.index("<head>"):]
    assert head.startswith("<head><style data-exhibit-kit=\"edit\">")
    edit_js = "<script>" + (kit.KIT_DIR / "edit.js").read_text(encoding="utf-8") + "</script>"
    assert edit_js in page
    assert page.index(edit_js) < page.index("exhibit-print")  # before the bridge


def test_the_edit_script_runs_before_the_slide_decks_key_handler():
    page = kit.prepare_page(PLAIN, "slides", edit=True)
    assert page.index('data-exhibit-kit="edit"') < page.index('data-exhibit-kit="mold"')
    assert page.index("window.__exhibitMoldView") > page.index('data-exhibit-kit="edit"')
    deck = kit.prepare_page(LEGACY_PRESETS.joinpath("slides.html").read_text(encoding="utf-8"), "page", edit=True)
    assert 'data-exhibit-kit="edit"' in deck and "data-ex-id=" in deck


def test_only_the_viewers_edit_copy_gets_stamps_and_the_edit_script():
    for page in (kit.prepare_page(PLAIN, "page"), kit.prepare_page(PLAIN, "slides"),
                 kit.inject_bridge(PLAIN), kit.inject_bridge(PLAIN, thumbnail=True, snapshot=True)):
        assert "data-ex-id" not in page and 'data-exhibit-kit="edit"' not in page
    meta, _ = exhibits.save_version("T", "<p>x</p>")
    for flags in ({"check": True}, {"outline": True}):
        page = kit.prepare_page(PLAIN, "page", edit=True, exhibit_id=meta["id"], **flags)
        assert "data-ex-id" not in page and 'data-exhibit-kit="edit"' not in page


def test_stamping_does_not_change_what_the_kit_decides_about_a_page():
    for page in (CHARTED, DIAGRAM, PLAIN, "<p>x</p><pre>code</pre>"):
        plain = kit.prepare_page(page, "page")
        edited = kit.prepare_page(page, "page", edit=True)
        assert kit.has_items(page) == kit.has_items(source.stamp(page))
        for marker in ("exhibit.chart", "exhibit-diagram", "__exhibitItems", "window.__exhibitLoad"):
            assert (marker in plain) == (marker in edited), marker


# ---------------------------------------------------------------- views


def test_scripts_go_after_the_head_tag_not_into_comments_or_header_tags():
    assert kit.insert_in_head("<html><head><title>t</title></head></html>", "X") == "<html><head>X<title>t</title></head></html>"
    assert kit.insert_in_head("<p>no head</p>", "X") == "X<p>no head</p>"
    page = "<!-- guidance: put <head> first --><html><head class='a'><header>h</header></head></html>"
    inserted = kit.insert_in_head(page, "X")
    assert inserted.index("X") > inserted.index("<head class='a'>")
    assert inserted.index("X") < inserted.index("<header>")
    assert kit.insert_in_head("<header>h</header>", "X") == "X<header>h</header>"


def test_molds_lay_a_freeform_page_out_as_slides_or_document_pages():
    slides, document = kit.mold_scripts("slides"), kit.mold_scripts("document")
    assert "const MIN_SHRINK = 0.25;" in slides and 'querySelectorAll("section.ex-slide")' in slides  # the page's own slides
    # Not ".slide": slides.js (the old preset decks' navigation) styles and counts every .slide on load.
    assert "(continued)" not in slides  # a slide never carries on to another
    assert '<style data-exhibit-kit="mold">' in slides and '<style data-exhibit-kit="mold">' in document
    assert "MT = 96, MS = 96, MB = 96" in document  # the document paginator
    assert "orphans: 2; widows: 2;" in document
    assert "<script>window.__exhibitMoldView = true</script>" not in slides and "exhibit-thumbs-request" not in slides
    view = kit.mold_scripts("slides", view=True)
    assert view.startswith("<script>window.__exhibitMoldView = true</script>")
    assert "exhibit-thumbs-request" in view
    assert "const standalone = parent === window, thumbnail = false" in view  # the deck controls
    assert "exhibit-thumbs-request" in kit.mold_scripts("document", view=True)
    picture = kit.mold_scripts("slides", view=True, thumbnail=True)  # a gallery picture: no controls, no thumbnails
    assert "const standalone = parent === window, thumbnail = true" in picture and "exhibit-thumbs-request" not in picture
    with pytest.raises(KeyError):
        kit.mold_scripts("poster")
    for block in _script_blocks(slides + document + view):
        assert "</script" not in block


def test_a_view_is_applied_to_freeform_pages_only():
    slides = kit.prepare_page(PLAIN, "slides")
    assert "<script>window.__exhibitMoldView = true</script>" in slides and "window.exhibit = {" in slides
    assert slides.index("window.exhibit = {") < slides.index("<script>window.__exhibitMoldView = true</script>")
    assert "<script>window.__exhibitMoldView = true</script>" not in kit.prepare_page(PLAIN, "page")
    assert "MT = 96, MS = 96, MB = 96" in kit.prepare_page(PLAIN, "document")
    # An old deck keeps its own slides, and the check looks at the page as the viewer draws it first.
    deck = (LEGACY_PRESETS / "slides.html").read_text(encoding="utf-8")
    assert "<script>window.__exhibitMoldView = true</script>" not in kit.prepare_page(deck, "slides")
    assert "<script>window.__exhibitMoldView = true</script>" not in kit.prepare_page(PLAIN, "slides", check=True)


def test_the_slides_kit_marks_a_thumbnail_copy():
    assert "thumbnail = true" in kit._slides_script(True)  # pylint: disable=protected-access
    assert "thumbnail = false" in kit._slides_script(False)  # pylint: disable=protected-access


def test_the_shared_modules_do_not_import_openjiuwen(tmp_path):
    # The Gateway imports these too, and it doesn't carry the agent framework.
    root = Path(__file__).resolve().parents[4]
    script = (
        f"import sys; sys.path.insert(0, {str(root)!r}); "
        "import jiuwenswarm.common.exhibit.settings, jiuwenswarm.common.exhibit.store, jiuwenswarm.common.exhibit.kit, "
        "jiuwenswarm.common.exhibit.check, jiuwenswarm.common.exhibit.notes, jiuwenswarm.common.exhibit.locate, "
        "jiuwenswarm.common.exhibit.source; "
        "assert not [m for m in sys.modules if m.split('.')[0] == 'openjiuwen'], 'openjiuwen was imported'; print('OK')"
    )
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120, check=False,
                          env={**os.environ, "JIUWENSWARM_DATA_DIR": str(tmp_path / "data")})
    assert done.returncode == 0 and done.stdout.strip().endswith("OK"), done.stderr[-2000:]


def test_the_item_rail_is_labelled_in_the_viewers_language():
    page = "<html><head></head><body><pre>code</pre><div class='ex-callout'>Note</div></body></html>"
    english = kit.prepare_page(page, "page")
    chinese = kit.prepare_page(page, "page", lang="zh")
    assert '"edit": "Edit data"' in english and "编辑数据" not in english
    assert '"edit": "编辑数据"' in chinese
    assert kit.prepare_page(page, "page", lang="fr") == english  # unknown languages fall back to English
    # The outline's item names stay English for the agent whatever the viewer's language.
    assert '"edit": "Edit data"' in kit.prepare_page(page, "page", outline=True, exhibit_id=None)
