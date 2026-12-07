"""Tests for the page check and the outline: browser lookup, how a page is opened, and real-browser runs."""

from __future__ import annotations

import asyncio
import json
import os
import types
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname

import pytest

from jiuwenswarm.common.exhibit import check, exhibits, kit, locate, notes, settings

LEGACY_PRESETS = Path(__file__).resolve().parent / "fixtures" / "legacy-presets"


@pytest.fixture(name="root")
def _root(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "exhibits"
    monkeypatch.setattr(locate, "exhibits_root", lambda: folder)
    monkeypatch.setattr(settings, "exhibit_render_check_enabled", lambda: True)
    return folder


def _save(html: str = "<h2>A</h2><p>x</p>", title: str = "T") -> tuple[str, int]:
    meta, version = exhibits.save_version(title, html)
    return meta["id"], version


class FakeBrowser:
    """Stands in for subprocess.run of a headless browser: records the command and the page it was given."""

    def __init__(self, dom: str = "", raises: Exception | None = None) -> None:
        self.dom, self.raises = dom, raises
        self.commands: list[list[str]] = []
        self.pages: list[str] = []

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        link = next(arg for arg in command if arg.startswith("file:"))
        self.pages.append(Path(url2pathname(urlparse(link).path)).read_text(encoding="utf-8"))
        if self.raises:
            raise self.raises
        return types.SimpleNamespace(returncode=0, stdout=self.dom.encode("utf-8"), stderr=b"")


def _script(element_id: str, value: object) -> str:
    return f'<html><body><script id="{element_id}" type="application/json">{json.dumps(value)}</script></body></html>'


# ---------------------------------------------------------------- finding and starting a browser


@pytest.fixture(name="no_system_browser")
def _no_system_browser(monkeypatch, tmp_path):
    for name in ("EXHIBIT_PDF_BROWSER", "PLAYWRIGHT_BROWSERS_PATH", "LOCALAPPDATA"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(check.shutil, "which", lambda name: None)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    prepared = []
    monkeypatch.setattr(check, "ensure_browser_libs", prepared.append)
    return prepared


def test_no_browser_is_found_when_none_is_installed(no_system_browser):
    assert check.find_browser() is None
    assert no_system_browser == []


def test_a_browser_named_in_the_environment_comes_first(no_system_browser, monkeypatch, tmp_path):
    fake = tmp_path / "my-browser"
    fake.write_text("", encoding="utf-8")
    monkeypatch.setenv("EXHIBIT_PDF_BROWSER", str(fake))
    assert check.find_browser() == str(fake)
    assert no_system_browser == [str(fake)]  # its libraries are checked before it is used


def test_playwrights_chromium_is_found_when_no_system_browser_exists(no_system_browser, monkeypatch, tmp_path):
    shell = tmp_path / "pw" / "chromium_headless_shell-1234" / "chrome-headless-shell-linux64" / "chrome-headless-shell"
    shell.parent.mkdir(parents=True)
    shell.write_text("", encoding="utf-8")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "pw"))
    if os.name == "nt":
        pytest.skip("Playwright's Chromium is looked for on Linux and macOS only")
    assert check.find_browser() == str(shell)
    assert check.playwright_browser(str(shell))
    assert not check.playwright_browser("/usr/bin/google-chrome")


def test_the_browser_lib_cache_is_under_the_data_root(monkeypatch, tmp_path):
    monkeypatch.delenv("EXHIBIT_BROWSER_LIBS", raising=False)
    monkeypatch.setattr(check, "get_root_dir", lambda: tmp_path / "data")
    assert check.browser_lib_root() == tmp_path / "data" / "cache" / "exhibits" / "browser-libs"
    assert check.browser_lib_path() == check.browser_lib_root() / "usr" / "lib" / "x86_64-linux-gnu"
    monkeypatch.setenv("EXHIBIT_BROWSER_LIBS", str(tmp_path / "elsewhere"))
    assert check.browser_lib_root() == tmp_path / "elsewhere"


def test_the_browser_runs_without_a_compatibility_layer_and_with_its_libraries(monkeypatch, tmp_path):
    monkeypatch.setenv("EXHIBIT_BROWSER_LIBS", str(tmp_path / "libs"))
    monkeypatch.setenv("__COMPAT_LAYER", "DetectorsAppHealth")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/lib")
    assert "__COMPAT_LAYER" not in check.browser_env("msedge.exe")
    assert "LD_LIBRARY_PATH" not in {k: v for k, v in check.browser_env("/usr/bin/chrome").items() if v.startswith(str(tmp_path))}
    check.browser_lib_path().mkdir(parents=True)
    chromium = "/home/u/.cache/ms-playwright/chromium_headless_shell-1/chrome-headless-shell"
    assert check.browser_env(chromium)["LD_LIBRARY_PATH"] == f"{check.browser_lib_path()}:/opt/lib"
    assert check.browser_env("/usr/bin/google-chrome")["LD_LIBRARY_PATH"] == "/opt/lib"  # a system Chrome needs none


def test_missing_browser_libraries_are_fetched_into_the_data_root_once(monkeypatch, tmp_path):
    monkeypatch.setenv("EXHIBIT_BROWSER_LIBS", str(tmp_path / "libs"))
    monkeypatch.setattr(check, "_BROWSER_LIBS_READY", set())
    monkeypatch.setattr(check, "_BROWSER_LIBS_TRIED", set())
    monkeypatch.setattr(check.shutil, "which", lambda name: f"/usr/bin/{name}")
    missing = iter([["libnss3.so"], ["libnss3.so"], []])  # missing, missing again under the lock, then found
    monkeypatch.setattr(check, "_missing_browser_libs", lambda browser: next(missing))
    ran = []

    def fake_run(command, **kwargs):
        ran.append(command)
        if command[0] == "apt-get":
            Path(kwargs["cwd"], "libnss3.deb").write_bytes(b"deb")
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(check.subprocess, "run", fake_run)
    check.ensure_browser_libs("/x/chrome-headless-shell")
    assert ran[0][:3] == ["apt-get", "download", "libnspr4"]
    assert ran[1][:2] == ["dpkg-deb", "-x"] and ran[1][3] == str(tmp_path / "libs")
    check.ensure_browser_libs("/x/chrome-headless-shell")  # ready: no second try
    assert len(ran) == 2


def test_nothing_is_fetched_when_the_libraries_are_there_or_apt_is_missing(monkeypatch):
    monkeypatch.setattr(check, "_BROWSER_LIBS_READY", set())
    monkeypatch.setattr(check, "_BROWSER_LIBS_TRIED", set())
    monkeypatch.setattr(check.subprocess, "run", lambda *a, **k: pytest.fail("ran a command"))
    monkeypatch.setattr(check, "_missing_browser_libs", lambda browser: [])
    check.ensure_browser_libs("/x/a")
    assert "/x/a" in check._BROWSER_LIBS_READY  # pylint: disable=protected-access
    monkeypatch.setattr(check, "_missing_browser_libs", lambda browser: ["libnss3.so"])
    monkeypatch.setattr(check.shutil, "which", lambda name: None)
    check.ensure_browser_libs("/x/b")  # no apt-get: nothing to try
    check.ensure_browser_libs("/x/b")


# ---------------------------------------------------------------- how a page is opened


def test_the_page_is_opened_from_a_temporary_file_with_file_urls_for_its_libraries(root, monkeypatch):
    exhibit_id, version = _save('<div id="c"></div><script>exhibit.chart("#c", {type: "line"})</script>')
    exhibits.apply_data_op(exhibit_id, {"op": "set", "key": "streak", "value": 5})
    fake = FakeBrowser(_script("exhibit-check", {"errors": [], "text": "Hello"}))
    monkeypatch.setattr(check, "find_browser", lambda: "/usr/bin/chrome")
    monkeypatch.setattr(check.subprocess, "run", fake)
    report = check.render_check(exhibit_id, exhibits.exhibit_html(exhibit_id, version)[0])
    assert report == {"errors": [], "text": "Hello"}
    command = fake.commands[0]
    assert command[0] == "/usr/bin/chrome"
    for flag in ("--headless=new", "--disable-background-networking", "--disable-component-update", "--disable-breakpad",
                 "--dump-dom", "--virtual-time-budget=6000"):
        assert flag in command
    assert command[-1].startswith("file://") and command[-1].endswith("/page.html")
    page = fake.pages[0]
    lib_url = kit.LIB_DIR.as_uri() + "/"
    assert f'window.__exhibitLibBase = "{lib_url}";' in page  # the libraries are read from the host's lib folder
    assert "http://" not in page.split("</head>")[0] and "127.0.0.1" not in page
    assert 'content="' + kit.page_csp("file:") + '"' in page  # the page keeps the policy it has in the viewer
    assert page.index('<meta charset="utf-8">') < page.index("window.__exhibitLibBase")
    assert 'id = "exhibit-check"' in page and 'const values = {"streak": 5' in page  # a copy of the saved data
    assert exhibits.read_data(exhibit_id) == {"streak": 5}
    assert not Path(url2pathname(urlparse(command[-1]).path)).exists()  # the temporary folder is gone


def test_a_page_with_no_report_is_not_a_failure(root, monkeypatch):
    exhibit_id, version = _save()
    monkeypatch.setattr(check, "find_browser", lambda: "/usr/bin/chrome")
    monkeypatch.setattr(check.subprocess, "run", FakeBrowser("<html>no report</html>"))
    assert check.render_check(exhibit_id, exhibits.exhibit_html(exhibit_id, version)[0]) is None
    monkeypatch.setattr(check.subprocess, "run", FakeBrowser(_script("exhibit-check", [1])))
    assert check.render_check(exhibit_id, exhibits.exhibit_html(exhibit_id, version)[0]) is None  # not an object
    monkeypatch.setattr(check.subprocess, "run", FakeBrowser('<script id="exhibit-check">{not json</script>'))
    assert check.render_check(exhibit_id, exhibits.exhibit_html(exhibit_id, version)[0]) is None
    monkeypatch.setattr(check.subprocess, "run", FakeBrowser(raises=OSError("no browser here")))
    assert check.render_check(exhibit_id, exhibits.exhibit_html(exhibit_id, version)[0]) is None
    monkeypatch.setattr(check.subprocess, "run", FakeBrowser(raises=check.subprocess.TimeoutExpired("x", 1)))
    assert check.render_check(exhibit_id, exhibits.exhibit_html(exhibit_id, version)[0]) is None


def test_the_check_is_skipped_when_switched_off_or_when_there_is_no_browser(root, monkeypatch):
    exhibit_id, version = _save()
    monkeypatch.setattr(check.subprocess, "run", lambda *a, **k: pytest.fail("started a browser"))
    monkeypatch.setattr(check, "find_browser", lambda: None)
    assert check.render_check(exhibit_id, exhibits.exhibit_html(exhibit_id, version)[0]) is None
    monkeypatch.setattr(check, "find_browser", lambda: "/usr/bin/chrome")
    monkeypatch.setattr(settings, "exhibit_render_check_enabled", lambda: False)
    assert check.render_check(exhibit_id, exhibits.exhibit_html(exhibit_id, version)[0]) is None
    assert check.outline(exhibit_id, version, "freeform") is None


# ---------------------------------------------------------------- the outline


def test_read_uses_a_kept_outline_and_never_lays_out_twice(root, monkeypatch):
    exhibit_id, version = _save()
    monkeypatch.setattr(check.subprocess, "run", lambda *a, **k: pytest.fail("laid out again"))
    exhibits.keep_outline(exhibit_id, version, "old", {"slides": [{"slide": 1, "title": "A"}]})
    kept = check.outline(exhibit_id, version, "freeform", kept_any=True)  # an earlier build's, taken as it is
    assert kept == {"slides": [{"slide": 1, "title": "A"}]}
    monkeypatch.setattr(check, "find_browser", lambda: None)
    assert check.outline(exhibit_id, version, "freeform") is None  # show wants this build's, and there is no browser
    exhibits.keep_outline(exhibit_id, version, "old", None)  # a layout that failed is kept as such
    assert check.outline(exhibit_id, version, "freeform", kept_any=True) is None
    exhibits.keep_outline(exhibit_id, version, kit.page_version(), {"pages": [{"page": 1}]})
    assert check.outline(exhibit_id, version, "freeform") == {"pages": [{"page": 1}]}  # this build's: used by show too


def test_a_version_is_laid_out_once_per_view_and_kept(root, monkeypatch):
    exhibit_id, version = _save()
    reports = {"slides": {"slides": [{"slide": 1, "title": "A"}]}, "document": {"pages": [{"page": 1}]}}

    class ByView(FakeBrowser):
        def __call__(self, command, **kwargs):
            link = next(arg for arg in command if arg.startswith("file:"))
            page = Path(url2pathname(urlparse(link).path)).read_text(encoding="utf-8")
            view = "slides" if "<script>window.__exhibitMoldView = true</script>" in page else "document"
            self.dom = _script("exhibit-outline", reports[view])
            self.commands.append(command)
            self.pages.append(page)
            return types.SimpleNamespace(returncode=0, stdout=self.dom.encode("utf-8"), stderr=b"")

    fake = ByView()
    monkeypatch.setattr(check, "find_browser", lambda: "/usr/bin/chrome")
    monkeypatch.setattr(check.subprocess, "run", fake)
    expected = {"slides": [{"slide": 1, "title": "A"}], "pages": [{"page": 1}]}
    assert check.outline(exhibit_id, version, "freeform") == expected
    assert len(fake.commands) == 2  # a freeform page is laid out in both views
    assert all("--virtual-time-budget=8000" in command for command in fake.commands)
    assert all('id = "exhibit-outline"' in page and 'const values = ' in page for page in fake.pages)
    kept = exhibits.load_outline(exhibit_id, version)
    assert kept == {"build": kit.page_version(), "outline": expected}
    assert check.outline(exhibit_id, version, "freeform") == expected  # kept: no third run
    assert len(fake.commands) == 2
    other_id, other_version = _save("<p>other</p>", "Other")
    assert check.outline(other_id, other_version, "charts") is None  # an old charts page has no views to lay out
    assert len(fake.commands) == 2
    deck_id, deck_version = _save((LEGACY_PRESETS / "slides.html").read_text(encoding="utf-8"), "Deck")
    check.outline(deck_id, deck_version, "slides")
    assert len(fake.commands) == 3 and "<script>window.__exhibitMoldView = true</script>" not in fake.pages[-1]


def test_a_failed_layout_is_kept_so_it_is_not_tried_again(root, monkeypatch):
    exhibit_id, version = _save()
    monkeypatch.setattr(check, "find_browser", lambda: "/usr/bin/chrome")
    fake = FakeBrowser("<html>nothing</html>")
    monkeypatch.setattr(check.subprocess, "run", fake)
    assert check.outline(exhibit_id, version, "document") is None
    assert len(fake.commands) == 1
    assert check.outline(exhibit_id, version, "document", kept_any=True) is None
    assert len(fake.commands) == 1


# ---------------------------------------------------------------- the settings


def test_the_switches_default_to_on_and_follow_the_config(monkeypatch):
    for config, enabled, render_check in (
        ({}, True, True),
        ({"exhibit": None}, True, True),
        ({"exhibit": {}}, True, True),
        ({"exhibit": {"enabled": True, "render_check": True}}, True, True),
        ({"exhibit": {"enabled": False}}, False, True),
        ({"exhibit": {"render_check": False}}, True, False),
        ({"exhibit": {"enabled": "false", "render_check": "off"}}, False, False),
        ({"exhibit": {"enabled": "true", "render_check": "yes"}}, True, True),
        ({"exhibit": {"enabled": 0, "render_check": 1}}, False, True),
        ({"exhibit": {"enabled": None}}, True, True),
        ({"exhibit": "on"}, True, True),
    ):
        monkeypatch.setattr(settings, "get_config", lambda config=config: config)
        assert (settings.exhibit_enabled(), settings.exhibit_render_check_enabled()) == (enabled, render_check), config


def test_an_unreadable_config_leaves_the_feature_on(monkeypatch):
    def broken():
        raise OSError("config.yaml is locked")

    monkeypatch.setattr(settings, "get_config", broken)
    assert settings.exhibit_enabled() is True
    assert settings.exhibit_render_check_enabled() is True


def test_the_default_config_template_has_the_exhibit_section():
    import yaml

    template = Path(kit.__file__).resolve().parents[2] / "resources" / "config.yaml"
    section = yaml.safe_load(template.read_text(encoding="utf-8"))["exhibit"]
    assert section == {"enabled": True, "render_check": True}


# ---------------------------------------------------------------- real browser


@pytest.fixture(name="browser")
def _browser(root, monkeypatch):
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
    exhibit_id, version = _save("<h1>Probe</h1>", "Probe")
    report = check.render_check(exhibit_id, exhibits.exhibit_html(exhibit_id, version)[0])
    if report is None:
        pytest.skip("the browser found can't print a page here")
    exhibits.delete_exhibit(exhibit_id)
    return path


def _checked(html: str, title: str = "Page") -> tuple[str, int, dict | None]:
    exhibit_id, version = _save(html, title)
    return exhibit_id, version, check.render_check(exhibit_id, exhibits.exhibit_html(exhibit_id, version)[0])


def test_a_clean_page_is_read_back_as_the_user_sees_it(browser):
    _, _, report = _checked("<h1>Hello</h1><p>World</p>")
    assert report["errors"] == []
    assert notes.page_text(report) == "Hello\nWorld"
    assert notes.check_note(report) is None


def test_broken_diagrams_and_script_errors_are_reported(browser):
    _, _, report = _checked('<pre class="exhibit-diagram">stateDiagram-v2\n  A --> "Two words"\n  %% steps: off</pre>'
                            '<script>throw new Error("boom")</script><script>console.error("bad data", 3)</script>')
    note = notes.check_note(report)
    assert "Diagram 1 couldn't be drawn. Mermaid says: Parse error" in note
    assert "Script error: Uncaught Error: boom" in note
    assert "Script error: bad data 3" in note


def test_diagrams_and_charts_are_drawn_from_the_vendored_libraries_with_no_network(browser):
    _, _, report = _checked('<h2>Flow</h2><pre class="exhibit-diagram">flowchart LR\n  A[Start] --> B[End]\n  %% steps: off</pre>'
                            '<div id="c"></div><script>exhibit.chart("#c", {type: "bar", yLabel: "Units", x: ["Jan", "Feb"], '
                            'series: {North: [42, 45]}})</script>')
    assert report["errors"] == []
    assert [d["state"] for d in report["diagrams"]] == ["drawn"]
    text = notes.page_text(report)
    assert "Start" in text and "End" in text  # Mermaid drew the labels
    assert "Units" in text and "Jan" in text  # ECharts drew the axis


def test_every_chart_type_draws(browser):
    x, two = ["Alpha", "Beta", "Gamma"], {"A": [1, 5, 3], "B": [4, 2, 6]}
    specs = {
        "line": {"x": x, "series": two}, "area": {"x": x, "series": two}, "bar": {"x": x, "series": {"Change": [3, -2, 5]}},
        "scatter": {"series": {"P": [[1, 2], [3, 4]]}}, "pie": {"data": {"a": 1, "b": 2}}, "donut": {"data": {"a": 1, "b": 2}},
        "histogram": {"series": {"T": [1, 2, 2, 3, 3, 3, 4, 9]}}, "boxplot": {"series": {"T": [1, 2, 2, 3, 3, 3, 4, 19], "U": [5, 6, 7]}},
        "dot": {"x": x, "series": {"A": [1, None, 3], "B": [4, 2, 6]}}, "heatmap": {"x": x, "series": two},
        "calendar": {"data": {"2026-03-01": 4, "2026-04-12": 7}}, "waterfall": {"x": x, "series": {"Change": [10, -4, 3]}},
        "funnel": {"data": {"Seen": 100, "Tried": 40, "Paid": 9}}, "treemap": {"data": {"G / a": 3, "G / b": 2, "c": 4}},
        "sunburst": {"data": {"G / a": 3, "G / b": 2, "c": 4}}, "sankey": {"data": {"In → Out": 5, "In → Lost": 2}},
        "radar": {"x": ["p", "q", "r"], "series": two},
        "candlestick": {"x": x, "series": {"Open": [10, 11, 10.4], "Close": [11, 10.5, 11.2], "Low": [9.8, 10.2, 10.1],
                                           "High": [11.2, 11.4, 11.5], "5-day average": [10.5, 10.8, 10.9]}},
    }
    calls = "".join(f'<div id="c-{k}"></div><script>exhibit.chart("#c-{k}", {json.dumps({"type": k, "title": k, "yLabel": "Units", **v})})</script>'
                    for k, v in specs.items())
    _, _, report = _checked('<main style="max-width:960px;margin:0 auto"><h1>Every type</h1>' + calls + "</main>")
    assert report["errors"] == []  # no script errors, nothing the kit refused


def test_pages_can_save_and_read_their_data_in_the_check_without_touching_the_real_data(browser):
    page = ('<p id="out">waiting</p><script>(async () => { await exhibit.set("ticks", 2);'
            ' const t = await exhibit.get("ticks"); const old = await exhibit.get("streak");'
            ' document.getElementById("out").textContent = "ticks " + t + ", streak " + old; })();</script>')
    exhibit_id, version = _save(page, "Saves")
    exhibits.apply_data_op(exhibit_id, {"op": "set", "key": "streak", "value": 5})
    report = check.render_check(exhibit_id, exhibits.exhibit_html(exhibit_id, version)[0])
    assert notes.page_text(report) == "ticks 2, streak 5"
    assert report["errors"] == []
    assert exhibits.read_data(exhibit_id) == {"streak": 5}  # the check saved nothing for real


def test_page_rules_are_found_in_a_real_page(browser):
    rows = "".join(f"<tr><td>Setup {i}</td><td>{i * 3}</td><td>{i}%</td></tr>" for i in range(1, 4))
    table = f"<table><tr><th>Setup</th><th>Score</th><th>Share</th></tr>{rows}</table>"
    sections = "".join(f'<h2 id="s{i}">Part {i}</h2><p>Text.</p>' for i in range(1, 4))
    menu = "<ul>" + "".join(f'<li><a href="#s{i}">Part {i}</a></li>' for i in range(1, 4)) + "</ul>"
    broken = notes.page_rules(_checked(f"<h1>Scores</h1>{table}")[2], "freeform")
    assert "read-only table of numbers" in broken[0]
    assert any("Navigation built into the page" in p for p in notes.page_rules(_checked(menu + sections)[2], "freeform"))
    assert any("“🧠 Semantic”" in p for p in notes.page_rules(_checked("<h2>🧠 Semantic</h2><p>Text.</p>")[2], "freeform"))
    # Allowed: an editable table, media symbols on buttons, a single link to a section.
    editable = table.replace("<td>", "<td contenteditable>")
    ok = f'<h1>Scores</h1>{editable}<button>▶ Play</button><button>⏸ Pause</button><a href="#s1">Jump</a>{sections}'
    assert notes.page_rules(_checked(ok)[2], "freeform") == []
    # Prose in a box is advice, not a refusal.
    boxed = _checked('<h1>Methods</h1><div style="border:1px solid #ccc;padding:12px"><h3>Keyword</h3><p>'
                     + "Matches memories to the question by the words they share. " * 4 + "</p></div>")[2]
    assert notes.page_rules(boxed, "freeform") == []
    assert "1 block of text is drawn in a box or card (“Keyword Matches memories" in notes.layout_note(boxed, "freeform")


def test_the_old_preset_pages_pass_the_page_rules(browser):
    for name in ("document", "charts", "slides"):
        report = _checked((LEGACY_PRESETS / f"{name}.html").read_text(encoding="utf-8"), f"Sample {name}")[2]
        assert notes.page_rules(report, name) == [], name


def test_chart_advice_is_given_from_a_real_page(browser):
    chart = ('<h3>Correct answers by setup</h3><div id="c"></div><script>exhibit.chart("#c", {type: "bar", '
             'title: "Correct answers by setup", x: ["Reflect", "Recall", "JWMemory", "Auto"], series: {Score: [37, 35, 33, 31]}})</script>')
    shown = notes.layout_note(_checked("<h1>Scores</h1>" + chart)[2], "freeform")
    assert "“Correct answers by setup” repeats the chart's own title" in shown
    assert "The value axis of “Correct answers by setup” has no name" in shown
    named = _checked('<div id="n"></div><script>exhibit.chart("#n", {type: "bar", title: "Scores", yLabel: "Questions correct (of 40)", '
                     'better: "higher", x: ["A", "B"], series: {Score: [37, 35]}})</script>')[2]
    assert "has no name" not in (notes.layout_note(named, "freeform") or "")
    bar = '<div class="ex-score"><span>{0}</span><div class="ex-track"><div class="ex-fill" style="width:50%"></div></div><span>36 / 72</span></div>'
    lone = notes.layout_note(_checked("<h1>Lone</h1><p>Text.</p>" + bar.format("Keyword"))[2], "freeform")
    assert "A score bar stands alone (“Keyword" in lone
    pair = notes.layout_note(_checked("<h1>Pair</h1><div>" + bar.format("Keyword") + bar.format("Semantic") + "</div>")[2], "freeform")
    assert "score bar" not in (pair or "")


def test_page_parts_are_styled_and_the_page_css_can_win(browser):
    prose = "Retrieval was the bottleneck for JWMemory: it saved 97% of the facts but delivered 76%. " * 2
    probe = ('<script>document.body.insertAdjacentText("beforeend", " EDGES " + [...document.querySelectorAll(".ex-callout")]'
             '.map((e) => getComputedStyle(e).borderLeftColor).join("|") + " STEP " + getComputedStyle(document.querySelector(".ex-steps li")).paddingLeft'
             ' + " LIST " + getComputedStyle(document.querySelector(".ex-panel ul")).paddingLeft);</script>')
    body = (f'<main style="max-width:960px;margin:0 auto"><h1>Parts</h1><aside class="ex-callout"><p>{prose}</p></aside><div class="mine"><aside class="ex-callout"><p>{prose}</p></aside></div>'
            f'<div class="ex-panel"><h4>Problems</h4><ul><li>{prose}</li></ul></div><ol class="ex-steps"><li><b>Retrieve</b>Each method searches.</li></ol></main>')
    # A page with a blanket reset and no CSS for the parts: the reset doesn't flatten them, and there's no note.
    reset = _checked("<style>* { margin: 0; padding: 0; } li { margin-bottom: .7rem; }</style>" + body + probe)[2]
    assert notes.layout_note(reset, "freeform") is None
    assert "EDGES rgb(255, 136, 33)|rgb(255, 136, 33) STEP 46px LIST 20px" in reset["text"]
    # A page that restyles a part on purpose: its rule wins, and the note asks whether the user wanted that.
    mine = _checked("<style>.mine .ex-callout { border-left-color: rgb(0, 128, 0); }</style>" + body + probe)[2]
    assert "EDGES rgb(255, 136, 33)|rgb(0, 128, 0)" in mine["text"]
    assert "The page's own CSS restyles Exhibit's page parts (.ex-callout)" in notes.layout_note(mine, "freeform")
    refs = _checked('<h1>Refs</h1><ol class="ex-refs"><li>1. LongMemEval.md</li><li>2. Agents.md</li></ol>')[2]
    assert "Reference items start with their own number (“1. LongMemEval.md”" in notes.layout_note(refs, "freeform")


def test_show_and_read_say_what_is_on_each_slide_and_page(browser):
    words = " ".join(["plans"] * 900)
    diagram = '<pre class="exhibit-diagram" data-name="Approval flow">flowchart LR\n A --> B</pre>'
    # The Document view cuts a page at its headings; the Slides view shows the page's own <section class="ex-slide">s.
    page = (f"<h1>Report</h1><p>Short intro.</p><h2>Costs</h2><p>Spending went up.</p>{diagram}"
            f"<h2>Detail</h2><p>{words}</p><h2>Next steps</h2><p>Hire two people.</p>")
    deck = ('<section class="ex-slide"><h1>Report</h1><p>Short intro.</p></section>'
            f'<section class="ex-slide"><h2>Costs</h2><p>Spending went up.</p>{diagram}</section>'
            f'<section class="ex-slide"><h2>Detail</h2><p>{words}</p></section>'
            '<section class="ex-slide"><h2>Next steps</h2><p>Hire two people.</p></section>')
    exhibit_id, version = _save(page, "Report")
    outline = check.outline(exhibit_id, version, "freeform")
    pages = outline["pages"]
    assert "slides" not in outline  # no slide sections: nothing to show as slides
    assert len(pages) >= 2
    assert "diagram: Approval flow" in pages[0]["has"]
    assert any(p.get("continues") == "Detail" for p in pages[1:]), pages
    assert exhibits.load_outline(exhibit_id, version)["outline"] == outline
    deck_id, deck_version = _save(deck, "Deck")
    slides = check.outline(deck_id, deck_version, "freeform")["slides"]
    assert [s["title"] for s in slides] == ["Report", "Costs", "Detail", "Next steps"]  # never a "(continued)" slide
    assert slides[0]["kind"] == "title"
    assert "diagram: Approval flow" in slides[1]["has"]
    assert slides[2].get("shrunk_to") and not slides[3].get("shrunk_to")  # too much for one slide: shrunk to fit


def test_the_pages_own_drawings_are_named_in_the_outline(browser):
    icon = '<button><svg width="16" height="16" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6"/></svg> Play</button>'
    page = ('<main style="max-width:960px;margin:0 auto"><h1>Trip</h1><h2>Where we drove</h2>' + icon
            + '<svg id="route" aria-label="Route map" width="600" height="300"><rect width="600" height="300" fill="#eee"/></svg>'
            + '<h2>Speed over time</h2><figure><canvas id="speed" width="500" height="240"></canvas>'
            + "<figcaption>Speed</figcaption></figure></main>")
    exhibit_id, version = _save(page, "Trip")
    has = [h for p in check.outline(exhibit_id, version, "freeform")["pages"] for h in p.get("has", [])]
    assert has == ["drawing: Route map", "drawing: Speed over time"]


def test_text_that_is_too_small_to_read_is_reported_for_the_pages_own_drawings(browser):
    tiny = _checked('<svg viewBox="0 0 2400 300" width="100%"><text x="10" y="40" font-size="16">Alpha</text>'
                    '<text x="900" y="40" font-size="16">Beta</text></svg>')[2]
    assert "Drawing 1 (it starts “Alpha Beta”) has text drawn at" in notes.check_note(tiny)
    # A wide Mermaid diagram stays readable on its own: the kit scrolls it instead of shrinking it.
    events = "\n".join(f"  2026-{m:02d} : Milestone number {m}" for m in range(1, 13))
    wide = _checked(f'<pre class="exhibit-diagram">timeline\n{events}</pre>')[2]
    assert "too small to read" not in (notes.check_note(wide) or "")



def test_show_through_the_tool_checks_the_page_in_the_browser(browser):
    from jiuwenswarm.agents.harness.common.tools.exhibit_tool import ExhibitTool

    tool = ExhibitTool()

    def run(**inputs):
        return asyncio.run(tool.invoke(inputs))

    clean = run(action="show", title="Clean", html="<h1>Hello</h1><p>World</p>")
    assert clean["success"] and "note" not in clean
    assert clean["page_text"] == "Hello\nWorld"
    assert "slides" not in clean and clean["pages"][0]["headings"] == ["Hello"]  # no slide sections, no slides
    assert clean["exhibit"]["version"] == 1
    broken = run(action="show", title="Broken", html='<pre class="exhibit-diagram">stateDiagram-v2\n  A --> "Two words"\n  %% steps: off</pre>')
    assert "Diagram 1 couldn't be drawn. Mermaid says: Parse error" in broken["note"]
    rule = run(action="show", title="Rule", html="<h2>🧠 Semantic</h2><p>Text.</p>")
    assert (rule["success"], rule["error_code"]) == (False, "page_rules")
    assert [m["title"] for m in exhibits.list_exhibits()] == ["Broken", "Clean"]  # the refused page was never saved
    read = run(action="read", exhibit_id=clean["exhibit_id"])
    assert read.get("slides") == clean.get("slides") and read["pages"] == clean["pages"]  # kept next to the version
