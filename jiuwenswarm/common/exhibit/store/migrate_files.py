"""Read the two filesystem layouts shipped before the HTML exhibit store used SQLite."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from pathlib import Path
from typing import Any

from jiuwenswarm.common.exhibit.store.base import EXHIBIT_ID_RE

logger = logging.getLogger(__name__)
_PICTURE = re.compile(r"picture-v(\d+)-(dark|light)-(.+)\.png")


def _read(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _versions(db: sqlite3.Connection, folder: Path, meta: dict[str, Any]) -> None:
    records = {v["version"]: v for v in meta.get("versions", [])}
    numbers = set(records)
    versions_dir = folder / "versions"
    if versions_dir.is_dir():
        numbers.update(int(p.name) for p in versions_dir.iterdir() if p.is_dir() and p.name.isdigit())
    numbers.update(int(p.stem[1:]) for p in folder.glob("v*.html") if p.stem[1:].isdigit())
    for number in sorted(numbers):
        directory = versions_dir / str(number)
        page = directory / "page.html"
        if not page.is_file():
            page = folder / f"v{number}.html"
        record = _read(directory / "meta.json", records.get(number, {}))
        outline_path = directory / "outline.json"
        if not outline_path.is_file():
            outline_path = folder / f"outline-v{number}.json"
        outline = _read(outline_path, None)
        db.execute("INSERT INTO versions(id,number,record,page,changed,outline) VALUES (?,?,?,?,?,?)", (
            folder.name, number, json.dumps({**record, "version": number}), page.read_text(encoding="utf-8"),
            page.stat().st_mtime, json.dumps(outline) if outline is not None else None,
        ))


def _pictures(db: sqlite3.Connection, folder: Path) -> None:
    for path in sorted(folder.glob("picture-v*.png"), key=lambda p: p.stat().st_mtime):
        match = _PICTURE.fullmatch(path.name)
        if match:
            number, scheme, build = match.groups()
            db.execute("INSERT OR REPLACE INTO pictures VALUES (?,?,?,?,?,?)", (
                folder.name, scheme == "dark", int(number), build, path.read_bytes(), path.stat().st_mtime,
            ))


def import_files(db: sqlite3.Connection, root: Path) -> None:
    """Import in the caller's transaction, including partially converted version folders and legacy UI state."""
    gallery = _read(root / "gallery.json", {})
    old_pins = []
    for folder in root.iterdir():
        meta_path = folder / "meta.json"
        if not EXHIBIT_ID_RE.fullmatch(folder.name) or not meta_path.is_file():
            continue
        try:
            meta = _read(meta_path, None)
        except (ValueError, UnicodeError):
            meta = None
        if not isinstance(meta, dict) or meta.get("id") != folder.name:
            logger.warning("Skipping unreadable legacy exhibit record %s", meta_path)
            continue
        ui = _read(folder / "ui.json", {})
        if ui.get("view") in ("slides", "page", "document"):
            meta["view"] = ui["view"]
        if isinstance(ui.get("pinned_at"), str):
            old_pins.append((ui["pinned_at"], folder.name))
        data_path = folder / "data.json"
        db.execute("INSERT INTO exhibits VALUES (?,?,?,?,?)", (
            folder.name, json.dumps({k: v for k, v in meta.items() if k != "versions"}),
            meta_path.stat().st_mtime, json.dumps(_read(data_path, {})),
            data_path.stat().st_mtime if data_path.is_file() else None,
        ))
        _versions(db, folder, meta)
        _pictures(db, folder)
    if old_pins:
        kept = gallery.setdefault("pinned", [])
        kept.extend(exhibit_id for _, exhibit_id in sorted(old_pins) if exhibit_id not in kept)
    db.execute("INSERT INTO gallery VALUES (1,?)", (json.dumps(gallery),))
