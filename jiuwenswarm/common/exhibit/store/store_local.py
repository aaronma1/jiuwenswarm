"""Exhibit storage, local backend: files under the tenant's workspace root. Picked in store.py.

Only plain reads and writes live here. The rules (ids, titles, version numbers, page checks) stay in exhibits.py.
store_remote.py has the same functions for the database API. The layout is the Exhibit plugin's (store_local.py there),
under `<workspace root>/exhibits` (per tenant in the enterprise edition):

    <id>/meta.json                  the exhibit's record: id, title, summary, view (the last one shown),
                                    selected_version, created, updated, session_id
    <id>/data.json                  what the page saved (window.exhibit, Edit data), shared by all versions
    <id>/picture-v<n>-<light|dark>-<build>.png   the gallery picture, one per colour scheme, of version n (the
                                    selected one when it was made); build is a hash of the page kit
    <id>/versions/<n>/page.html     each version's page
    <id>/versions/<n>/meta.json     the version's record: version, created, preset (its kind), session_id
    <id>/versions/<n>/outline.json  the version's slides and pages, with the kit build that laid it out
    gallery.json                    pinned exhibits, earliest pinned first
    .locks/                         the store lock (base.LOCK)

A version folder is created once and never replaced. Every write goes through a temporary file and `os.replace`;
reads take no lock and only ever see complete files. A delete renames the folder to .deleted-<id> under the lock
and then removes it, so a reader finds the exhibit gone rather than half deleted.

Exhibits saved by the first built-in release (v<n>.html, outline-v<n>.json, the versions list in meta.json, ui.json
per exhibit) are converted to this layout the first time a process opens the root (_convert_old_layout), each one
copied to .backup-old-layout/<id>/ first.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import uuid
from pathlib import Path
from typing import Any

from jiuwenswarm.common.exhibit import locate
from jiuwenswarm.common.exhibit.store.base import EXHIBIT_ID_RE, LOCK, MAX_DATA_BYTES, ExhibitError

logger = logging.getLogger(__name__)

DELETED_PREFIX = ".deleted-"
GALLERY_FILE = "gallery.json"

# ---------------------------------------------------------------- files


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _atomic_write(path: Path, text: str) -> None:
    _atomic_write_bytes(path, text.encode("utf-8"))


def _exhibits_root() -> Path:
    root = locate.exhibits_root()
    _convert_once(root)
    return root


def _exhibit_dir(exhibit_id: Any) -> Path:
    if not isinstance(exhibit_id, str) or not EXHIBIT_ID_RE.match(exhibit_id):
        raise ExhibitError("invalid_exhibit_id", "exhibit_id must be an id returned by the exhibit tool.")
    return _exhibits_root() / exhibit_id


def _version_dir(exhibit_id: str, version: int) -> Path:
    return _exhibit_dir(exhibit_id) / "versions" / str(version)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- exhibit records (meta.json)


def _is_exhibit(folder: Path) -> bool:
    return not folder.name.startswith(".") and (folder / "meta.json").is_file() and (folder / "versions").is_dir()


def exists(exhibit_id: Any) -> bool:
    """Whether there is an exhibit with this id."""
    return (isinstance(exhibit_id, str) and EXHIBIT_ID_RE.match(exhibit_id) is not None
            and _is_exhibit(_exhibits_root() / exhibit_id))


def _versions(folder: Path) -> list[dict[str, Any]]:
    """The records of an exhibit's versions, oldest first."""
    found = []
    try:
        names = [p.name for p in (folder / "versions").iterdir() if p.name.isdigit()]
    except OSError:
        return []
    for number in sorted(int(n) for n in names):
        record = _read_json(folder / "versions" / str(number) / "meta.json")
        if isinstance(record, dict):
            found.append({**record, "version": number})
    return found


def _with_versions(folder: Path, meta: Any) -> dict[str, Any] | None:
    if not isinstance(meta, dict):
        return None
    return {**meta, "versions": _versions(folder)}


def load_meta(exhibit_id: Any) -> dict[str, Any]:
    """The exhibit's record, with "versions": its versions' records, oldest first."""
    folder = _exhibit_dir(exhibit_id)
    meta = _with_versions(folder, _read_json(folder / "meta.json")) if _is_exhibit(folder) else None
    if meta is None:
        raise ExhibitError("exhibit_not_found", f"No exhibit with id {exhibit_id}. To make a new exhibit, leave "
                           "exhibit_id out; the tool creates the id. To find an existing one, use action list.")
    return meta


def save_meta(meta: dict[str, Any]) -> None:
    """Save the exhibit's own record. Its "versions" aren't kept here: each version keeps its own record."""
    _atomic_write(_exhibit_dir(meta["id"]) / "meta.json",
                  json.dumps({k: v for k, v in meta.items() if k != "versions"}, indent=1))


def save_new_exhibit(meta: dict[str, Any], page: str) -> None:
    """Store a new exhibit: its first version (page and record), then its own record, so a record never lacks its
    page. Refused (FileExistsError) if the exhibit exists."""
    folder = _exhibit_dir(meta["id"])
    if (folder / "meta.json").exists():
        raise FileExistsError(str(folder))
    save_new_exhibit_html(meta["id"], 1, page, meta["versions"][0])
    save_meta(meta)


def list_metas() -> list[dict[str, Any]]:
    """Every exhibit's record (with its versions), newest created first. Unreadable records are skipped."""
    root = _exhibits_root()
    exhibits = []
    if root.is_dir():
        for folder in root.iterdir():
            if _is_exhibit(folder):
                meta = _with_versions(folder, _read_json(folder / "meta.json"))
                if meta is not None:
                    exhibits.append(meta)
    exhibits.sort(key=lambda m: m.get("created", ""), reverse=True)  # newest first
    return exhibits


def ids_with_code(code: str) -> list[str]:
    """Ids of the exhibits whose id ends in this short code, most recently changed first.

    New codes are unique; more than one match only happens with exhibits made before the plugin's 0.2.2.
    """
    root = _exhibits_root()
    found = [f for f in root.glob(f"*-{code.lower()}") if _is_exhibit(f)] if root.is_dir() else []
    found.sort(key=lambda f: (f / "meta.json").stat().st_mtime, reverse=True)
    return [f.name for f in found]


def code_in_use(code: str) -> bool:
    """Whether any exhibit folder (even one without a record, or one being deleted) ends in this short code."""
    root = _exhibits_root()
    return root.is_dir() and any(root.glob(f"*-{code}"))


def delete_exhibit(exhibit_id: str) -> None:
    """Remove the exhibit and everything kept for it."""
    with LOCK:
        folder = _exhibit_dir(exhibit_id)
        trash = folder.with_name(DELETED_PREFIX + exhibit_id)
        shutil.rmtree(trash, ignore_errors=True)  # left by an earlier delete that was cut short
        try:
            folder.rename(trash)
        except FileNotFoundError:
            raise ExhibitError("exhibit_not_found", f"No exhibit with id {exhibit_id}.") from None
    shutil.rmtree(trash, ignore_errors=True)


# ---------------------------------------------------------------- versions (versions/<n>/)


def load_exhibit_html(exhibit_id: str, version: int) -> str:
    return (_version_dir(exhibit_id, version) / "page.html").read_text(encoding="utf-8")


def save_new_exhibit_html(exhibit_id: str, version: int, page: str, record: dict[str, Any]) -> None:
    """Create a version: its folder, page and record. Refused (FileExistsError) if the version exists: a version is
    never replaced."""
    folder = _version_dir(exhibit_id, version)
    folder.parent.mkdir(parents=True, exist_ok=True)
    folder.mkdir()
    _atomic_write(folder / "page.html", page)
    _atomic_write(folder / "meta.json", json.dumps({**record, "version": version}, indent=1))


def version_head(exhibit_id: str, version: int, size: int) -> tuple[float, str]:
    """When a version's page was written and its first size bytes, for reading tags near the top without loading
    the whole page. Raises OSError if there's no such page."""
    path = _version_dir(exhibit_id, version) / "page.html"
    stamp = path.stat().st_mtime
    with open(path, "rb") as handle:
        return stamp, handle.read(size).decode("utf-8", "ignore")


# ---------------------------------------------------------------- saved data (data.json)


def load_exhibit_data(exhibit_id: str) -> dict[str, Any]:
    try:
        data = json.loads((_exhibit_dir(exhibit_id) / "data.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    return data if isinstance(data, dict) else {}


def save_new_data(exhibit_id: str, op: Any, key: Any = None, value: Any = None) -> dict[str, Any]:
    """Change the saved data: set a key's value, delete a key, or clear it all (op set, delete or clear). Returns the
    data as saved. Nothing is saved if the data would be over MAX_DATA_BYTES."""
    with LOCK:
        data = load_exhibit_data(exhibit_id)
        if op == "set":
            data[key] = value
        elif op == "delete":
            data.pop(key, None)
        elif op == "clear":
            data = {}
        else:
            raise ExhibitError("invalid_input", "op must be set, delete or clear.")
        text = json.dumps(data, ensure_ascii=False)
        if len(text.encode("utf-8")) > MAX_DATA_BYTES:
            raise ExhibitError("too_large", "Saved data for this exhibit would be over 1 MB.")
        _atomic_write(_exhibit_dir(exhibit_id) / "data.json", text)
        return data


def data_changed(exhibit_id: str) -> float | None:
    """When the saved data last changed (a timestamp), or None if nothing was ever saved."""
    try:
        return (_exhibit_dir(exhibit_id) / "data.json").stat().st_mtime
    except OSError:
        return None


# ---------------------------------------------------------------- outlines (versions/<n>/outline.json)


def load_exhibit_outline(exhibit_id: str, version: int) -> Any:
    """The stored {"build", "outline"} of a version as saved, or None if there's none or it can't be read."""
    return _read_json(_version_dir(exhibit_id, version) / "outline.json")


def save_new_exhibit_outline(exhibit_id: str, version: int, record: dict[str, Any]) -> None:
    _atomic_write(_version_dir(exhibit_id, version) / "outline.json", json.dumps(record))


# ---------------------------------------------------------------- gallery pictures (picture-v<n>-*.png)


def _pictures(exhibit_id: str, dark: bool) -> list[Path]:
    return list(_exhibit_dir(exhibit_id).glob(f"picture-v*-{'dark' if dark else 'light'}-*.png"))


def load_exhibit_thumbnail(exhibit_id: str, dark: bool) -> dict[str, Any] | None:
    """The exhibit's picture in a colour scheme, whatever version and build it shows: {"png": bytes, "version": the
    version pictured, "build": the build that made it, "made": when (a timestamp)}, or None."""
    kept = []
    for path in _pictures(exhibit_id, dark):
        try:
            kept.append((path.stat().st_mtime, path))
        except OSError:
            pass
    if not kept:
        return None
    made, path = max(kept)
    try:
        png = path.read_bytes()
        version, _, build = path.stem.split("-", 3)[1:]
        return {"png": png, "version": int(version[1:]), "build": build, "made": made}
    except (OSError, ValueError):
        return None


def update_exhibit_thumbnail(exhibit_id: str, version: int, dark: bool, build: str, png: bytes) -> None:
    """Keep a new picture of a version in a colour scheme, made by this build, in place of the exhibit's one
    (removed after the new one is written: it may be on show until then)."""
    path = _exhibit_dir(exhibit_id) / f"picture-v{version}-{'dark' if dark else 'light'}-{build}.png"
    _atomic_write_bytes(path, png)
    for old in _pictures(exhibit_id, dark):
        if old != path:
            try:
                old.unlink()
            except OSError:
                pass


# ---------------------------------------------------------------- gallery state (gallery.json)


def load_gallery() -> dict[str, Any]:
    """{"pinned": [...]} as stored (the caller checks the ids), {} if none."""
    state = _read_json(_exhibits_root() / GALLERY_FILE)
    return state if isinstance(state, dict) else {}


def save_gallery(state: dict[str, Any]) -> None:
    _atomic_write(_exhibits_root() / GALLERY_FILE, json.dumps(state))


# ---------------------------------------------------------------- converting the first built-in layout

_OLD_VERSION_FILE = re.compile(r"^v(\d+)\.html$")
_OLD_OUTLINE_FILE = re.compile(r"^outline-v(\d+)\.json$")
_converted: set[str] = set()
_convert_lock = threading.Lock()


def _convert_once(root: Path) -> None:
    """Convert the exhibits under root from the first built-in layout, once per root per process."""
    key = str(root)
    if key in _converted:
        return
    with _convert_lock:
        if key in _converted:
            return
        _converted.add(key)  # before converting: the conversion itself reads through this backend
        try:
            _convert_old_layout(root)
        except Exception:  # pylint: disable=broad-exception-caught - an exhibit left unconverted is skipped, not fatal
            logger.warning("[exhibit] converting old exhibits under %s failed", root, exc_info=True)


def _old_layout(folder: Path) -> bool:
    if folder.name.startswith(".") or not EXHIBIT_ID_RE.match(folder.name) or not (folder / "meta.json").is_file():
        return False
    return (not (folder / "versions").is_dir() or (folder / "ui.json").exists()
            or any(_OLD_VERSION_FILE.match(p.name) for p in folder.iterdir()))


def _convert_old_layout(root: Path) -> None:
    """Move every exhibit in the first built-in layout to the current one; idempotent, so a cut-short run resumes.

    v<n>.html -> versions/<n>/page.html, the meta.json versions list -> versions/<n>/meta.json, outline-v<n>.json ->
    versions/<n>/outline.json, ui.json's view -> meta.json's view, ui.json's pin times -> gallery.json's pin order.
    Old gallery pictures (under the data root's cache) aren't moved: they are made again on demand.
    """
    if not root.is_dir():
        return
    folders = [f for f in root.iterdir() if f.is_dir() and _old_layout(f)]
    if not folders:
        return
    with LOCK:
        pins: list[tuple[str, str]] = []
        for folder in folders:
            backup = root / ".backup-old-layout" / folder.name
            if not backup.exists():
                shutil.copytree(folder, backup)
            meta = _read_json(folder / "meta.json")
            if not isinstance(meta, dict):
                continue
            records = {v["version"]: v for v in meta.get("versions") or []
                       if isinstance(v, dict) and isinstance(v.get("version"), int)}
            for path in list(folder.iterdir()):
                found = _OLD_VERSION_FILE.match(path.name)
                if found:
                    number = int(found.group(1))
                    target = folder / "versions" / str(number)
                    target.mkdir(parents=True, exist_ok=True)
                    if not (target / "meta.json").exists():
                        _atomic_write(target / "meta.json",
                                      json.dumps({**records.get(number, {}), "version": number}, indent=1))
                    os.replace(path, target / "page.html")
            for path in list(folder.iterdir()):
                found = _OLD_OUTLINE_FILE.match(path.name)
                if found and (folder / "versions" / found.group(1)).is_dir():
                    os.replace(path, folder / "versions" / found.group(1) / "outline.json")
            ui = _read_json(folder / "ui.json")
            if isinstance(ui, dict):
                if ui.get("view") in ("page", "slides", "document"):
                    meta["view"] = ui["view"]
                if isinstance(ui.get("pinned_at"), str):
                    pins.append((ui["pinned_at"], folder.name))
            (folder / "versions").mkdir(exist_ok=True)
            meta.pop("versions", None)
            _atomic_write(folder / "meta.json", json.dumps(meta, indent=1))
        if pins:
            state = _read_json(root / GALLERY_FILE)
            state = state if isinstance(state, dict) else {}
            kept = [i for i in state.get("pinned") or [] if isinstance(i, str)]
            state["pinned"] = kept + [i for _, i in sorted(pins) if i not in kept]
            _atomic_write(root / GALLERY_FILE, json.dumps(state))
        for folder in folders:  # only once the pins are in gallery.json: a cut-short run reads ui.json again
            (folder / "ui.json").unlink(missing_ok=True)
