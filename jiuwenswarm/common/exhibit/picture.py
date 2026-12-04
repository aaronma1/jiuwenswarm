"""Gallery pictures: one picture of an exhibit's selected version per colour scheme, made in a headless browser and kept.

The plugin's gallery once showed every exhibit as a live page, each running its scripts, charts and diagrams: with
a hundred exhibits, a hundred pages loaded at once. Now the selected version (exhibits.selected_version) is pictured
once, light and dark, at three times the size of a gallery card, and kept with the exhibit in the store
(store.update_exhibit_thumbnail): one picture per colour scheme, which an edit or picking another version replaces.
A picture is made again when the exhibit's saved data changes (the page may show it) or the page kit does (it draws
pages differently); until then the old one is shown and the new one is made in the background.

Runs in the Gateway, inside the exhibit plugin's RPC worker threads. Standard library only: no openjiuwen imports.
"""

from __future__ import annotations

import hashlib
import logging
import queue
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

from jiuwenswarm.common.exhibit import check, exhibits, kit
from jiuwenswarm.common.exhibit.store import store

logger = logging.getLogger(__name__)

PICTURE_SIZE = (1080, 648)  # three times a 360 x 216 card
PICTURE_TIMEOUT = 40
_slots = threading.Semaphore(4)  # pictures made at once, one browser each

_queue_lock = threading.Lock()
_waiting: queue.SimpleQueue = queue.SimpleQueue()
_queued: set[tuple[str, int, bool]] = set()
_workers: list[threading.Thread] = []


def picture_build() -> str:
    """The build a picture is made by: a picture is made again when the page kit (or the diagram look) changes."""
    return hashlib.sha1(kit.page_version().encode()).hexdigest()[:8]


def _fresh(exhibit_id: str, picture: dict[str, Any] | None, version: int) -> bool:
    """Whether a kept picture shows this version, made by this build after the exhibit's saved data last changed."""
    if not picture or picture.get("version") != version or picture.get("build") != picture_build():
        return False
    changed = store.data_changed(exhibit_id)
    return changed is None or changed <= picture["made"]


def gallery_picture(exhibit_id: str, version: int, dark: bool = False) -> tuple[bytes, bool] | None:
    """The PNG of the exhibit's selected version for the gallery, and whether it is up to date.

    A picture of this version that is out of date is returned as it is and made again in the background, so the
    gallery isn't blank after an update; with none of this version kept (a new exhibit, an edit, another version
    picked), it is made now (this can take seconds).

    Args:
        exhibit_id: The exhibit.
        version: The version to picture: only the selected one is pictured.
        dark: The dark colour scheme.

    Returns:
        The picture and whether it is current, or None when it isn't the selected version or can't be made (no
        browser, or the browser failed).

    Raises:
        ExhibitError: The exhibit or the version doesn't exist.
    """
    meta = exhibits.load_meta(exhibit_id)
    if not 1 <= version <= len(meta.get("versions") or []):
        raise exhibits.ExhibitError("version_not_found", f"Version {version} does not exist.")
    if version != exhibits.selected_version(meta):
        return None
    kept = store.load_exhibit_thumbnail(exhibit_id, dark)
    if _fresh(exhibit_id, kept, version):
        return kept["png"], True
    if check.find_browser() is None:
        return None
    if kept is not None and kept.get("version") == version:
        _make_later(exhibit_id, version, dark)
        return kept["png"], False
    made = _make(exhibit_id, version, dark)
    return (made["png"], True) if made else None


def _make_later(exhibit_id: str, version: int, dark: bool) -> None:
    """Make a picture again in the background: two at a time, so pictures a gallery waits for keep two slots."""
    job = (exhibit_id, version, dark)
    with _queue_lock:
        if job in _queued:
            return
        _queued.add(job)
        while len(_workers) < 2:
            _workers.append(threading.Thread(target=_worker, name="exhibit-picture", daemon=True))
            _workers[-1].start()
    _waiting.put(job)


def _worker() -> None:
    while True:
        job = _waiting.get()
        try:
            _make(*job)
        except Exception as exc:  # pylint: disable=broad-exception-caught - the exhibit may be gone; the kept picture stays
            logger.debug("[exhibit] picture of %s v%s not made: %s", job[0], job[1], exc)
        finally:
            with _queue_lock:
                _queued.discard(job)


def _make(exhibit_id: str, version: int, dark: bool) -> dict[str, Any] | None:
    """Picture a version in a headless browser and keep it; None when there is no browser, it failed, or the version
    is no longer the selected one."""
    browser = check.find_browser()
    if browser is None:
        return None
    with _slots:
        kept = store.load_exhibit_thumbnail(exhibit_id, dark)
        if _fresh(exhibit_id, kept, version):  # made while this waited
            return kept
        if version != exhibits.selected_version(exhibits.load_meta(exhibit_id)):
            return None  # edited, or another version picked, while this waited: the picture is of that one now
        page, _ = exhibits.exhibit_html(exhibit_id, version)
        view = exhibits.fixed_view(exhibits.load_meta(exhibit_id), version)  # pictured in its own format
        html = check.file_page(kit.picture_page(page, view, exhibit_id=exhibit_id, lib_base=check.FILE_LIB_BASE))
        with tempfile.TemporaryDirectory(prefix="exhibit-picture-", ignore_cleanup_errors=True) as work:
            source, shot = Path(work) / "page.html", Path(work) / "picture.png"
            source.write_text(html, encoding="utf-8")
            command = [
                browser, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                "--disable-extensions", "--hide-scrollbars", *check.QUIET_BROWSER,
                f"--window-size={PICTURE_SIZE[0]},{PICTURE_SIZE[1]}", "--virtual-time-budget=5000",
                f"--user-data-dir={Path(work) / 'profile'}", f"--screenshot={shot}",
                *(["--force-dark-mode", "--blink-settings=preferredColorScheme=0"] if dark else []),
                source.as_uri(),
            ]
            try:
                subprocess.run(command, capture_output=True, timeout=PICTURE_TIMEOUT, env=check.browser_env(browser),
                               check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                data = shot.read_bytes()
            except (subprocess.TimeoutExpired, OSError):
                return None
        if not data.startswith(b"\x89PNG"):
            return None
        try:
            with store.LOCK:
                if store.load_exhibit_html(exhibit_id, version) != page:
                    return None  # A later show in this prompt refined the same numbered version.
                store.update_exhibit_thumbnail(exhibit_id, version, dark, picture_build(), data)
        except (OSError, exhibits.ExhibitError):
            return None
        return store.load_exhibit_thumbnail(exhibit_id, dark)
