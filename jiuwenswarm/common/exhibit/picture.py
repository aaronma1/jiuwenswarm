"""Gallery pictures: one picture of an exhibit's latest version, made in a headless browser and kept.

The plugin's gallery once showed every exhibit as a live page, each running its scripts, charts and diagrams: with
a hundred exhibits, a hundred pages loaded at once. Now each version is pictured once, light and dark, at three times
the size of a gallery card, and kept under `<data root>/cache/exhibits/pictures/<id>/`. A picture is made again when
the exhibit's saved data changes (the page may show it) or the page kit does (it draws pages differently); until
then the old one is shown and the new one is made in the background.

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

from jiuwenswarm.common.exhibit import check, kit, locate, store

logger = logging.getLogger(__name__)

PICTURE_SIZE = (1080, 648)  # three times a 360 x 216 card
PICTURE_TIMEOUT = 40
_slots = threading.Semaphore(4)  # pictures made at once, one browser each

_queue_lock = threading.Lock()
_waiting: queue.SimpleQueue = queue.SimpleQueue()
_queued: set[tuple[str, int, bool]] = set()
_workers: list[threading.Thread] = []


def picture_path(exhibit_id: str, version: int, dark: bool) -> Path:
    """Where the picture of a version is kept for the current page kit."""
    key = hashlib.sha1(kit.page_version().encode()).hexdigest()[:8]
    return locate.pictures_root() / exhibit_id / f"v{version}-{'dark' if dark else 'light'}-{key}.png"


def _fresh(path: Path, exhibit_id: str) -> bool:
    """Whether a kept picture exists and is newer than the exhibit's saved data."""
    try:
        made = path.stat().st_mtime
    except OSError:
        return False
    try:
        return (store.exhibit_dir(exhibit_id) / "data.json").stat().st_mtime <= made
    except OSError:
        return True  # no saved data


def _kept(path: Path) -> Path | None:
    """The newest picture kept for this version and colour scheme, whatever kit or saved data it was made with."""
    kept = []
    for old in path.parent.glob(f"{path.name.rsplit('-', 1)[0]}-*.png"):
        try:
            kept.append((old.stat().st_mtime, old))
        except OSError:
            pass
    return max(kept)[1] if kept else None


def gallery_picture(exhibit_id: str, version: int, dark: bool = False) -> tuple[bytes, bool] | None:
    """The PNG of a version for the gallery, and whether it is up to date.

    An out-of-date picture is returned as it is and made again in the background, so the gallery isn't blank after
    an update; with none kept, it is made now (this can take seconds).

    Args:
        exhibit_id: The exhibit.
        version: The version to picture.
        dark: The dark colour scheme.

    Returns:
        The picture and whether it is current, or None when it can't be made (no browser, or the browser failed).

    Raises:
        ExhibitError: The exhibit or the version doesn't exist.
    """
    meta = store.load_meta(exhibit_id)
    if not 1 <= version <= len(meta.get("versions") or []):
        raise store.ExhibitError("version_not_found", f"Version {version} does not exist.")
    path = picture_path(exhibit_id, version, dark)
    if _fresh(path, exhibit_id):
        return _read(path, True)
    if check.find_browser() is None:
        return None
    kept = _kept(path)
    if kept is not None:
        _make_later(exhibit_id, version, dark)
        return _read(kept, False)
    made = _make(exhibit_id, version, dark)
    return _read(made, True) if made else None


def _read(path: Path, current: bool) -> tuple[bytes, bool] | None:
    try:
        return path.read_bytes(), current
    except OSError:
        return None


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


def _make(exhibit_id: str, version: int, dark: bool) -> Path | None:
    """Picture a version in a headless browser and keep it; None when there is no browser or it failed."""
    path = picture_path(exhibit_id, version, dark)
    browser = check.find_browser()
    if browser is None:
        return None
    with _slots:
        if _fresh(path, exhibit_id):  # made while this waited
            return path
        page, _ = store.exhibit_html(exhibit_id, version)
        html = check.file_page(kit.inject_bridge(page, thumbnail=True, snapshot=True, exhibit_id=exhibit_id,
                                                 lib_base=check.FILE_LIB_BASE))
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
            store.atomic_write_bytes(path, data)
        except OSError:
            return None
        for old in path.parent.glob(f"v{version}-{'dark' if dark else 'light'}-*.png"):
            if old != path:  # only once the new one is in place: the old one may be on show until then
                old.unlink(missing_ok=True)
        return path
