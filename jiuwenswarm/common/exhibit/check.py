"""The page check and the slide/page outline: a saved page opened in a headless browser and read back.

show used to return success for pages whose diagram never drew, because drawing happens later, in the user's
browser. Now it opens the saved page in a headless Chromium-based browser and reads back what happened: diagrams
that failed (with Mermaid's own message) or came out empty, script errors and console.error messages, and the
visible text, so the agent can see what the user will see.

The page under check is written to a temporary folder and opened as a file: URL, with the libraries referenced as
file: URLs of the host's lib folder, so nothing is served and nothing needs the network. Standard library only: no
openjiuwen imports.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from jiuwenswarm.common.exhibit import exhibits, kit, settings
from jiuwenswarm.common.paths import get_root_dir

CHECK_TIMEOUT = 30
OUTLINE_TIMEOUT = 40
OUTLINE_VIEWS = {"freeform": ("slides", "document"), "slides": ("slides",), "document": ("document",)}

# The background services of Edge off for the headless runs. With them on, Edge sometimes took ~15 s to shut down
# after the page was done (its output's last bytes held until it quit), and every run took longer to start and stop.
QUIET_BROWSER = (
    "--disable-background-networking", "--disable-component-update", "--disable-component-extensions-with-background-pages",
    "--disable-default-apps", "--disable-sync", "--no-pings", "--disable-breakpad", "--disable-crash-reporter",
    "--metrics-recording-only", "--no-service-autorun",
    "--disable-features=msEdgeProtocolLaunch,Translate,OptimizationHints,MediaRouter",
)

# ---------------------------------------------------------------- finding and starting a browser

_BROWSER_LIB_LOCK = threading.Lock()
_BROWSER_LIBS_READY: set[str] = set()
_BROWSER_LIBS_TRIED: set[str] = set()


def playwright_browser(browser: str) -> bool:
    """Whether a browser is a Chromium that Playwright downloaded (not a system Chrome), so the lib cache applies."""
    return any(part in browser for part in ("ms-playwright", "chrome-headless-shell", "/chromium-"))


def browser_lib_root() -> Path:
    """Where Playwright's Chromium dependencies are unpacked when the system has none (under the data root)."""
    explicit = os.environ.get("EXHIBIT_BROWSER_LIBS", "")
    return Path(explicit) if explicit else get_root_dir() / "cache" / "exhibits" / "browser-libs"


def browser_lib_path() -> Path:
    """The folder inside the lib cache that holds the shared libraries."""
    return browser_lib_root() / "usr" / "lib" / "x86_64-linux-gnu"


def browser_env(browser: str) -> dict[str, str]:
    """The environment for the headless browser.

    Without __COMPAT_LAYER: a Windows compatibility layer in it (a parent app's) makes Edge relaunch itself in a
    new process, so --dump-dom's output never reaches us and the browser outlives the call. LD_LIBRARY_PATH adds the
    libnspr4/libnss3 unpacked for Playwright's Chromium (see ensure_browser_libs).
    """
    env = {k: v for k, v in os.environ.items() if k.upper() != "__COMPAT_LAYER"}
    lib = browser_lib_path()
    if playwright_browser(browser) and lib.is_dir():
        env["LD_LIBRARY_PATH"] = str(lib) + ((":" + env["LD_LIBRARY_PATH"]) if env.get("LD_LIBRARY_PATH") else "")
    return env


def _missing_browser_libs(browser: str) -> list[str]:
    """The shared libraries the loader can't find for the browser, after the lib cache."""
    if os.name == "nt" or not shutil.which("ldd"):
        return []
    env = dict(os.environ)
    lib = browser_lib_path()
    if lib.is_dir():
        env["LD_LIBRARY_PATH"] = str(lib) + ((":" + env["LD_LIBRARY_PATH"]) if env.get("LD_LIBRARY_PATH") else "")
    try:
        done = subprocess.run(["ldd", browser], capture_output=True, text=True, timeout=5, env=env, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [line.strip().split(" ")[0] for line in done.stdout.splitlines() if "not found" in line]


def ensure_browser_libs(browser: str) -> None:
    """Make Playwright's Chromium runnable: it needs libnspr4/libnss3, which a bare Ubuntu may not have.

    Without root, fetch the two packages from apt and unpack them into the lib cache (best effort, once per
    process). A system install wins: this only runs when the loader still can't find them.
    """
    if browser in _BROWSER_LIBS_READY:
        return
    if not _missing_browser_libs(browser):
        _BROWSER_LIBS_READY.add(browser)
        return
    with _BROWSER_LIB_LOCK:
        if browser in _BROWSER_LIBS_READY or browser in _BROWSER_LIBS_TRIED:
            return
        _BROWSER_LIBS_TRIED.add(browser)  # one try per process, even if it fails
        if not _missing_browser_libs(browser):
            _BROWSER_LIBS_READY.add(browser)
            return
        if not (shutil.which("apt-get") and shutil.which("dpkg-deb")):
            return
        root = browser_lib_root()
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="exhibit-browser-libs-", ignore_cleanup_errors=True) as work:
            try:
                done = subprocess.run(["apt-get", "download", "libnspr4", "libnss3"], cwd=work,
                                      capture_output=True, text=True, timeout=180, check=False)
            except (OSError, subprocess.TimeoutExpired):
                return
            if done.returncode != 0:
                return
            for deb in sorted(Path(work).glob("*.deb")):
                try:
                    subprocess.run(["dpkg-deb", "-x", str(deb), str(root)], capture_output=True, timeout=60, check=False)
                except (OSError, subprocess.TimeoutExpired):
                    return
        if not _missing_browser_libs(browser):
            _BROWSER_LIBS_READY.add(browser)


def find_browser() -> str | None:
    """Path of a browser that can run headless: EXHIBIT_PDF_BROWSER, Edge, Chrome, then Playwright's Chromium.

    The last one may need libnspr4/libnss3; ensure_browser_libs puts them in the lib cache without root.

    Returns:
        The browser's path, or None when no Chromium-based browser is found.
    """
    local = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        os.environ.get("EXHIBIT_PDF_BROWSER", ""),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.join(local, r"Google\Chrome\Application\chrome.exe") if local else "",
        shutil.which("msedge") or "",
        shutil.which("chrome") or "",
        shutil.which("google-chrome") or "",
        shutil.which("chromium") or "",
        shutil.which("chromium-browser") or "",
    ]
    if os.name != "nt":
        roots = [os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""), str(Path.home() / ".cache" / "ms-playwright")]
        for root in roots:
            if not root or not os.path.isdir(root):
                continue
            for pattern in ("chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell",
                            "chromium-*/chrome-linux/chrome", "chromium-*/chrome-linux64/chrome"):
                candidates.extend(sorted(str(p) for p in Path(root).glob(pattern)))
    found = next((c for c in candidates if c and os.path.isfile(c)), None)
    if found:
        ensure_browser_libs(found)
    return found


def _headless_dom(browser: str, url: str, budget_ms: int, timeout: int, work: Path) -> str | None:
    """The page's DOM after budget_ms of (virtual) time in a headless browser, or None."""
    command = [
        browser, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
        "--disable-extensions", "--hide-scrollbars", "--window-size=1280,900", *QUIET_BROWSER,
        f"--virtual-time-budget={budget_ms}",
        f"--user-data-dir={work / 'profile'}", "--dump-dom", url,
    ]
    try:
        done = subprocess.run(command, capture_output=True, timeout=timeout, env=browser_env(browser), check=False,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (subprocess.TimeoutExpired, OSError):
        return None
    return done.stdout.decode("utf-8", "replace")


def _json_script(dom: str | None, element_id: str) -> dict | None:
    """The JSON a kit script wrote into <script id=element_id> of the page, or None."""
    found = dom and re.search(r'<script[^>]*\bid="' + element_id + r'"[^>]*>(.*?)</script>', dom, re.S)
    if not found:
        return None
    try:
        value = json.loads(found.group(1))  # script text isn't escaped when the DOM is written out
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


FILE_LIB_BASE = kit.LIB_DIR.as_uri() + "/"


def file_page(html: str) -> str:
    """A prepared page made ready to open from a file: in a headless browser, with the libraries as file: URLs.

    The page keeps the limits it has in the viewer: scripts only from the host's own libraries, no network
    requests, no forms. A page opened from a file with no charset would be read as Windows-1252, so say it.
    """
    policy = f'<meta http-equiv="Content-Security-Policy" content="{kit.page_csp("file:")}">'
    return kit.insert_in_head(html, '<meta charset="utf-8">' + policy)


def _read_in_browser(
    browser: str, exhibit_id: str, page: str, element_id: str, budget_ms: int, timeout: int,
    view: str = "page", check: bool = False, outline: bool = False,
) -> dict | None:
    """Open a page as a file: page in the browser, with the kit's reporting script, and read its JSON back.

    The page is passed in, not read from the store: show checks a version before it is saved.
    """
    html = file_page(kit.prepare_page(page, view, check=check, outline=outline, exhibit_id=exhibit_id,
                                      lib_base=FILE_LIB_BASE))
    # The browser may still hold files in its profile when we're done, so cleanup is best effort.
    with tempfile.TemporaryDirectory(prefix="exhibit-check-", ignore_cleanup_errors=True) as work:
        source = Path(work) / "page.html"
        source.write_text(html, encoding="utf-8")
        dom = _headless_dom(browser, source.as_uri(), budget_ms, timeout, Path(work))
    return _json_script(dom, element_id)


# ---------------------------------------------------------------- the page check


def render_check(exhibit_id: str, page: str) -> dict | None:
    """What a page does once drawn, from a headless browser: {"errors", "diagrams", "text", "layout", ...}.

    Args:
        exhibit_id: The exhibit (one not saved yet, for a new exhibit), whose saved data the page starts with.
        page: The page, as it will be saved.

    Returns:
        The report, or None when the check is switched off, there is no browser, or the browser didn't report back.
    """
    if not settings.exhibit_render_check_enabled():
        return None
    browser = find_browser()
    if browser is None:
        return None
    # 6 s: past the check script's last report at 4.5 s
    return _read_in_browser(browser, exhibit_id, page, "exhibit-check", 6000, CHECK_TIMEOUT, check=True)


# ---------------------------------------------------------------- the outline


def lay_out(exhibit_id: str, page: str, kind: str) -> tuple[bool, dict[str, Any] | None]:
    """What is on each slide and document page of a page, in the views it can be shown in, from a headless browser.

    Laid out one view at a time in parallel. Nothing is read from or written to the store: show lays a version out
    while it checks it, before saving it, and keeps the result with the version (exhibits.commit_version).

    Args:
        exhibit_id: The exhibit, whose saved data the page starts with.
        page: The page.
        kind: The version's kind (freeform, slides, document or charts).

    Returns:
        Whether it was laid out (False when there is nothing to lay out, the check is off, or there is no browser),
        and the outline ({"slides": [...], "pages": [...]}; a freeform page has both), None for a layout that failed.
    """
    views = OUTLINE_VIEWS.get(kind, ())
    if not views or not settings.exhibit_render_check_enabled():
        return False, None
    browser = find_browser()
    if browser is None:
        return False, None

    def run(view: str) -> list | None:
        found = _read_in_browser(browser, exhibit_id, page, "exhibit-outline", 8000, OUTLINE_TIMEOUT,
                                 view=view, outline=True)
        key = "slides" if view == "slides" else "pages"
        return found.get(key) if found and isinstance(found.get(key), list) else None

    with ThreadPoolExecutor(max_workers=len(views)) as pool:
        laid = dict(zip(views, pool.map(run, views)))
    result = {("slides" if v == "slides" else "pages"): laid[v] for v in views if laid[v] is not None}
    return True, result or None


def outline(exhibit_id: str, version: int, kind: str, kept_any: bool = False) -> dict[str, Any] | None:
    """What is on each slide and document page of a saved version: the outline kept with it, or laid out now.

    The layout depends on the kit build and the diagram look (kit.page_version). read (kept_any) takes whatever was
    kept, from an earlier build too, and only lays out a version that has nothing kept; a layout that failed is kept
    as such, so read doesn't try it again.

    Args:
        exhibit_id: The exhibit.
        version: The version.
        kind: The version's kind (freeform, slides, document or charts).
        kept_any: Accept a kept outline from any build.

    Returns:
        The outline, or None when there is nothing to lay out, the check is off, or there is no browser.
    """
    kept = exhibits.load_outline(exhibit_id, version)
    if kept is not None and "outline" in kept and (kept_any or kept.get("build") == kit.page_version()):
        return kept["outline"] or None
    if not OUTLINE_VIEWS.get(kind) or not settings.exhibit_render_check_enabled() or find_browser() is None:
        return None
    page, _ = exhibits.exhibit_html(exhibit_id, version)
    laid_out, result = lay_out(exhibit_id, page, kind)
    if laid_out:
        exhibits.keep_outline(exhibit_id, version, kit.page_version(), result, expected_page=page)
    return result
