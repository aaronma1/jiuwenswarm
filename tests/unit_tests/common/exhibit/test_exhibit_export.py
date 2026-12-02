"""Tests for exported files: standalone HTML, PDF printed by a browser, Markdown, and one item alone."""

from __future__ import annotations

import base64
import io
import os
import subprocess
import types
import zipfile
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname

import pytest

from jiuwenswarm.common.exhibit import check, export, kit, locate, store
from jiuwenswarm.common.exhibit.store import ExhibitError

LEGACY_PRESETS = Path(__file__).resolve().parent / "fixtures" / "legacy-presets"
PDF = b"%PDF-1.4\nfake\n%%EOF\n"
EM_DASH = "\N{EM DASH}"
CHART_PAGE = (
    '<!doctype html><html><head><title>T</title></head><body><h1>Findings</h1><p>An em dash \N{EM DASH} here.</p>'
    '<h2>Sales</h2><div id="sales"></div>'
    '<script>exhibit.chart("#sales", {type: "bar", title: "Sales", x: ["Jan", "Feb"], series: [{name: "Units", data: [3, 5]}]})</script>'
    '<h2>Flow</h2><pre class="exhibit-diagram" id="flow">flowchart LR\n A[Start] --> B[End]</pre></body></html>'
)


@pytest.fixture(name="root")
def _root(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "exhibits"
    monkeypatch.setattr(locate, "exhibits_root", lambda: folder)
    monkeypatch.setattr(locate, "pictures_root", lambda: tmp_path / "pictures")
    return folder


def _save(html: str = "<h2>A</h2><p>x</p>", title: str = "Report") -> str:
    return store.save_version(title, html)[0]["id"]


def _preset(name: str, title: str = "Preset") -> str:
    return _save((LEGACY_PRESETS / f"{name}.html").read_text(encoding="utf-8"), title)


class FakeBrowser:
    """Stands in for subprocess.run of a headless browser: writes a PDF where the command asks and keeps the page."""

    def __init__(self, data: bytes = PDF, returncode: int = 0) -> None:
        self.data, self.returncode = data, returncode
        self.commands: list[list[str]] = []
        self.kwargs: list[dict] = []
        self.pages: list[str] = []
        self.folders: list[Path] = []

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        self.kwargs.append(kwargs)
        source = Path(url2pathname(urlparse(command[-1]).path))
        self.pages.append(source.read_text(encoding="utf-8"))
        self.folders.append(source.parent)
        target = next(arg for arg in command if arg.startswith("--print-to-pdf=")).split("=", 1)[1]
        if self.data:
            Path(target).write_bytes(self.data)
        return types.SimpleNamespace(returncode=self.returncode)


@pytest.fixture(name="browser")
def _browser(monkeypatch) -> FakeBrowser:
    fake = FakeBrowser()
    monkeypatch.setattr(check, "find_browser", lambda: "/usr/bin/chrome")
    monkeypatch.setattr(export.subprocess, "run", fake)
    return fake


# ---------------------------------------------------------------- standalone HTML


def test_a_standalone_page_carries_what_it_needs_and_names_no_library_url(root):
    exhibit_id = _save(CHART_PAGE, "Findings")
    store.apply_data_op(exhibit_id, {"op": "set", "key": "count", "value": 41})
    result = export.export(exhibit_id, "html")
    page = result.data.decode("utf-8")
    assert (result.file_name, result.mime_type) == ("Findings.html", "text/html; charset=utf-8")
    assert page.startswith('<!doctype html><meta charset="utf-8">')
    assert '"count": 41' in page  # the saved data, as window.exhibit works on in a file
    assert "window.__exhibitLibBase =" not in page and "assets/lib" not in page
    assert page.count('<script data-exhibit-lib="echarts">') == 1  # the chart kit's library is inside
    assert page.count('<script data-exhibit-lib="mermaid">') == 1  # and so is the diagram kit's


def test_a_page_with_no_chart_or_diagram_gets_no_library(root):
    page = export.export(_save(), "html").data.decode("utf-8")
    assert "data-exhibit-lib" not in page
    assert len(page) < 100_000


def test_the_inlined_libraries_cannot_end_their_script_tag_early():
    for page in (CHART_PAGE, 'exhibit.chart("#c", {})'):
        for tag in kit.library_scripts(page).split('<script data-exhibit-lib="')[1:]:
            body = tag.split(">", 1)[1].rsplit("</script>", 1)[0]
            assert "</script" not in body.lower() and "<!--" not in body


def test_the_charset_comes_before_the_long_comments_of_an_old_preset(root):
    page = export.export(_preset("charts"), "html").data.decode("utf-8")
    assert page.index('<meta charset="utf-8">') < 100
    assert 'data-exhibit-lib="echarts"' in page  # a charts preset draws with the chart kit


def test_the_file_name_is_the_title_without_characters_windows_refuses(root):
    exhibit_id = _save(title='Q3: "plan" / 2026?')
    assert export.export(exhibit_id, "html").file_name == "Q3 plan 2026.html"
    assert export.file_stem("   ...  ") == "Exhibit"
    assert len(export.file_stem("x" * 300)) == 100


# ---------------------------------------------------------------- one item alone


def test_one_item_alone_is_named_in_the_file(root):
    exhibit_id = _save(CHART_PAGE, "Findings")
    result = export.export(exhibit_id, "html", item="chart:sales", item_name="Sales by month")
    page = result.data.decode("utf-8")
    assert result.file_name == "Findings - Sales by month.html"
    assert 'const wanted = "chart:sales";' in page and "window.__exhibitItems" in page
    assert export.export(exhibit_id, "html", item="chart:sales").file_name == "Findings.html"


def test_an_item_id_cannot_close_the_script_it_is_put_in():
    script = kit.item_only_script("chart:</script><b>\N{LINE SEPARATOR}")
    assert script.count("</script>") == 1
    assert "\\" + "u003c" in script and "\\" + "u2028" in script


@pytest.mark.parametrize("item", ["", "sales", "chart:", "table:sales", "chart:<b>", "chart:" + "x" * 121])
def test_an_item_that_is_not_a_chart_or_diagram_is_refused(root, item):
    with pytest.raises(export.ExportError) as caught:
        export.export(_save(CHART_PAGE), "html", item=item)
    assert caught.value.code == "invalid_params"


@pytest.mark.parametrize("fmt", ["md", "md-zip"])
def test_an_item_exports_only_as_html_or_pdf(root, fmt):
    with pytest.raises(export.ExportError) as caught:
        export.export(_preset("document"), fmt, item="chart:sales")
    assert caught.value.code == "invalid_params"


# ---------------------------------------------------------------- Markdown


def test_a_document_is_written_as_markdown_with_its_charts_as_data_urls(root):
    exhibit_id = _preset("document", "Q3 report")
    result = export.export(exhibit_id, "md")
    text = result.data.decode("utf-8")
    assert (result.file_name, result.mime_type) == ("Q3 report.md", "text/markdown; charset=utf-8")
    assert "# Support response times, Q3 2026" in text and "## 1. Background" in text
    assert "> [!note] Summary\n> - Median first response" in text
    assert "| Channel | Tickets | Weekday | Weekend | Satisfaction |\n| --- | ---: |" in text
    assert "**Figure 1.** Median hours" in text and "**Table 1.** Median hours" in text
    found = text.split("](data:image/svg+xml;base64,", 1)[1].split(")", 1)[0]
    svg = base64.b64decode(found).decode("utf-8")
    assert 'xmlns="http://www.w3.org/2000/svg"' in svg and 'viewBox="0 0 640 230"' in svg


def test_markdown_in_a_zip_keeps_the_charts_as_files(root):
    result = export.export(_preset("document", "Q3 report"), "md-zip")
    assert (result.file_name, result.mime_type) == ("Q3 report.zip", "application/zip")
    archive = zipfile.ZipFile(io.BytesIO(result.data))
    assert sorted(archive.namelist()) == ["Q3 report.md", "images/figure-1.svg"]
    assert "](images/figure-1.svg)" in archive.read("Q3 report.md").decode("utf-8")
    assert archive.read("images/figure-1.svg").decode("utf-8").startswith("<svg")


def test_meeting_notes_actions_are_ticked_from_the_saved_data(root):
    page = (
        '<!doctype html><html><head><meta name="exhibit-preset" content="document@2"></head><body><article class="sheet">'
        '<h1>Notes</h1><table class="actions"><tbody><tr data-id="a1"><td><input type="checkbox"></td><td>Publish</td><td>Ana</td></tr>'
        '<tr data-id="a2"><td><input type="checkbox"></td><td>Book</td><td>Ben</td></tr></tbody></table>'
        "<p>Costs $5 * 2 [not a link].</p></article></body></html>"
    )
    exhibit_id = _save(page, "Notes")
    store.apply_data_op(exhibit_id, {"op": "set", "key": "done", "value": ["a1"]})
    text = export.export(exhibit_id, "md").data.decode("utf-8")
    assert "- [x] Publish (Ana)\n- [ ] Book (Ben)" in text
    assert r"Costs $5 \* 2 \[not a link\]." in text


@pytest.mark.parametrize("fmt", ["md", "md-zip"])
@pytest.mark.parametrize("make", [lambda: _save(CHART_PAGE), lambda: _preset("slides"), lambda: _preset("charts")])
def test_markdown_is_only_for_document_pages(root, fmt, make):
    with pytest.raises(export.ExportError) as caught:
        export.export(make(), fmt)
    assert caught.value.code == "invalid_params"


# ---------------------------------------------------------------- PDF


def test_a_pdf_is_printed_from_a_file_with_the_network_off(root, browser):
    exhibit_id = _save(CHART_PAGE, "Findings")
    result = export.export(exhibit_id, "pdf")
    assert (result.file_name, result.mime_type, result.data) == ("Findings.pdf", "application/pdf", PDF)
    command, page = browser.commands[0], browser.pages[0]
    assert command[0] == "/usr/bin/chrome" and "--headless=new" in command and "--no-pdf-header-footer" in command
    assert "--host-resolver-rules=MAP * ~NOTFOUND" in command
    assert "--virtual-time-budget=5000" in command and not any(a.startswith("--window-size") for a in command)
    assert "connect-src 'none'" in page and "form-action 'none'" in page  # the viewer's limits apply while it renders
    assert 'classList.add("exhibit-paper")' in page
    assert page.index('<meta charset="utf-8">') < page.index("Content-Security-Policy")
    assert 'data-exhibit-lib="echarts"' in page  # libraries inside: nothing is fetched
    assert browser.kwargs[0]["timeout"] == export.PDF_TIMEOUT


def test_the_temporary_files_are_removed_after_a_pdf(root, browser):
    export.export(_save(), "pdf")
    assert browser.folders and not browser.folders[0].exists()


@pytest.mark.parametrize(
    ("view", "window", "suffix"),
    [("slides", "--window-size=1280,900", " (slides)"), ("document", "--window-size=816,1056", "")],
)
def test_a_freeform_page_is_printed_as_slides_or_document_pages(root, browser, view, window, suffix):
    result = export.export(_save(CHART_PAGE, "Findings"), "pdf", view=view)
    assert result.file_name == f"Findings{suffix}.pdf"
    assert window in browser.commands[0] and "--virtual-time-budget=10000" in browser.commands[0]
    assert kit.mold_scripts(view) in browser.pages[0]


def test_the_page_view_prints_the_page_as_it_is(root, browser):
    assert export.export(_save(), "pdf", view="page").file_name == "Report.pdf"
    assert not any(a.startswith("--window-size") for a in browser.commands[0])
    assert kit.mold_scripts("slides") not in browser.pages[0]


def test_a_preset_page_or_a_single_item_ignores_the_view(root, browser):
    export.export(_preset("slides"), "pdf", view="document")
    export.export(_save(CHART_PAGE), "pdf", view="slides", item="chart:sales", item_name="Sales")
    assert not any(a.startswith("--window-size") for command in browser.commands for a in command)
    assert kit.mold_scripts("document") not in browser.pages[0] and kit.mold_scripts("slides") not in browser.pages[1]
    assert 'const wanted = "chart:sales";' in browser.pages[1]


def test_one_item_prints_as_a_pdf_named_for_it(root, browser):
    result = export.export(_save(CHART_PAGE, "Findings"), "pdf", item="diagram:flow", item_name="Flow")
    assert result.file_name == "Findings - Flow.pdf"


def test_no_browser_means_no_pdf_but_html_still_works(root, monkeypatch):
    monkeypatch.setattr(check, "find_browser", lambda: None)
    exhibit_id = _save()
    with pytest.raises(export.ExportError) as caught:
        export.export(exhibit_id, "pdf")
    assert caught.value.code == "no_browser"
    assert export.export(exhibit_id, "html").file_name == "Report.html"


def test_a_browser_that_takes_too_long_is_a_timeout_and_leaves_no_files(root, monkeypatch):
    folders: list[Path] = []

    def hang(command, **kwargs):
        folders.append(Path(url2pathname(urlparse(command[-1]).path)).parent)
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(check, "find_browser", lambda: "/usr/bin/chrome")
    monkeypatch.setattr(export.subprocess, "run", hang)
    with pytest.raises(export.ExportError) as caught:
        export.export(_save(), "pdf")
    assert caught.value.code == "export_timeout"
    assert folders and not folders[0].exists()


def test_a_browser_that_cannot_start_is_a_failure(root, monkeypatch):
    def broken(command, **kwargs):
        raise OSError("exec format error")

    monkeypatch.setattr(check, "find_browser", lambda: "/usr/bin/chrome")
    monkeypatch.setattr(export.subprocess, "run", broken)
    with pytest.raises(export.ExportError) as caught:
        export.export(_save(), "pdf")
    assert caught.value.code == "export_failed" and "exec format error" in caught.value.message


def test_a_browser_that_exits_with_no_pdf_is_a_failure_at_once(root, monkeypatch):
    monkeypatch.setattr(check, "find_browser", lambda: "/usr/bin/chrome")
    monkeypatch.setattr(export.subprocess, "run", FakeBrowser(data=b"", returncode=1))
    with pytest.raises(export.ExportError) as caught:
        export.export(_save(), "pdf")
    assert caught.value.code == "export_failed"


def test_a_pdf_that_never_gets_finished_times_out(root, monkeypatch):
    monkeypatch.setattr(check, "find_browser", lambda: "/usr/bin/chrome")
    monkeypatch.setattr(export.subprocess, "run", FakeBrowser(data=b"%PDF-1.4 half written"))
    monkeypatch.setattr(export, "PDF_TIMEOUT", 0.3)
    monkeypatch.setattr(export.time, "sleep", lambda seconds: None)
    with pytest.raises(export.ExportError) as caught:
        export.export(_save(), "pdf")
    assert caught.value.code == "export_timeout"


# ---------------------------------------------------------------- refusals


def test_bad_parameters_are_refused_and_a_missing_exhibit_is_reported(root):
    exhibit_id = _save()
    for kwargs in ({"fmt": "docx"}, {"fmt": "pdf", "view": "wide"}):
        with pytest.raises(export.ExportError) as caught:
            export.export(exhibit_id, **kwargs)
        assert caught.value.code == "invalid_params"
    with pytest.raises(ExhibitError) as missing:
        export.export("nope-1234", "html")
    assert missing.value.error_code == "exhibit_not_found"
    with pytest.raises(ExhibitError):
        export.export(exhibit_id, "html", version=7)


def test_an_older_version_is_exported_when_asked_for(root):
    exhibit_id = _save("<p>first</p>")
    store.save_version("Report", "<p>second</p>", exhibit_id=exhibit_id)
    assert b"first" in export.export(exhibit_id, "html", version=1).data
    assert b"second" in export.export(exhibit_id, "html").data


# ---------------------------------------------------------------- a real browser

@pytest.fixture(name="real_browser")
def _real_browser(root, monkeypatch) -> str:
    # The tests run with a private home; a Chromium that Playwright downloaded for the real user is still found.
    if os.name != "nt":
        import pwd

        real_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
        cache = real_home / ".cache" / "ms-playwright"
        if not os.environ.get("PLAYWRIGHT_BROWSERS_PATH") and cache.is_dir():
            monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(cache))
        libs = real_home / ".jiuwenswarm" / "cache" / "exhibits" / "browser-libs"  # where the host unpacks them
        if not os.environ.get("EXHIBIT_BROWSER_LIBS") and libs.is_dir():
            monkeypatch.setenv("EXHIBIT_BROWSER_LIBS", str(libs))
    monkeypatch.setattr(check, "ensure_browser_libs", lambda browser: None)  # never fetch packages in a test
    path = check.find_browser()
    if path is None:
        pytest.skip("needs Edge, Chrome or Chromium")
    return path


def test_a_real_browser_prints_a_document_a_deck_and_a_freeform_page_to_pdf(real_browser):
    for exhibit_id, view in ((_preset("document"), None), (_preset("slides"), None), (_save(CHART_PAGE), "slides"),
                             (_save(CHART_PAGE), "document")):
        data = export.export(exhibit_id, "pdf", view=view).data
        assert data.startswith(b"%PDF") and b"%%EOF" in data[-1024:] and len(data) > 5_000


def test_a_real_browser_draws_a_standalone_page_offline(real_browser, tmp_path):
    browser = real_browser
    source = tmp_path / "page.html"
    source.write_bytes(export.export(_save(CHART_PAGE), "html").data)
    # No network and no host: the chart and the diagram draw from the libraries inside the file.
    command = [
        browser, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars", "--window-size=1280,900",
        *check.QUIET_BROWSER, "--host-resolver-rules=MAP * ~NOTFOUND", "--virtual-time-budget=6000",
        f"--user-data-dir={tmp_path / 'profile'}", "--dump-dom", source.as_uri(),
    ]
    done = subprocess.run(command, capture_output=True, timeout=90, env=check.browser_env(browser), check=False)
    dom = done.stdout.decode("utf-8", "replace")
    assert "_echarts_instance_" in dom
    assert 'data-state="drawn"' in dom
    assert EM_DASH in dom  # read as UTF-8


def test_a_real_browser_prints_one_chart_alone(real_browser):
    exhibit_id = _save(CHART_PAGE)
    whole = export.export(exhibit_id, "pdf").data
    alone = export.export(exhibit_id, "pdf", item="chart:sales", item_name="Sales").data
    assert alone.startswith(b"%PDF") and len(alone) < len(whole)


@pytest.mark.parametrize("kind, view, formats", [
    ("freeform", "page", ["html", "png"]),
    ("freeform", "slides", ["pdf"]),
    ("freeform", "document", ["pdf"]),
    ("document", "document", ["html", "md", "md-zip", "pdf", "png"]),
    ("slides", "slides", ["html", "pdf", "png"]),
    ("charts", "page", ["html", "pdf", "png"]),
])
def test_the_export_menu_offers_the_plugins_formats_for_each_view(kind, view, formats):
    assert export.offered_formats(kind, view) == formats
    assert set(formats) <= set(export.OFFERED)
