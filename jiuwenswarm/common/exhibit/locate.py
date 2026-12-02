"""Where exhibits live, and finding one by id, short code or reference.

Kept free of openjiuwen imports so both the AgentServer (tool, rail) and the Gateway
(application plugin RPCs) can use it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from jiuwenswarm.common.paths import get_root_dir, get_workspace_root_dir

EXHIBITS_DIR_NAME = "exhibits"
EXHIBIT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_CODE_RE = re.compile(r"^#?([0-9a-f]{6})$")
_CODE_IN_TEXT_RE = re.compile(r"#([0-9a-f]{6})\b")


def exhibits_root() -> Path:
    """The folder holding every exhibit: `<workspace root>/exhibits` (per tenant in the enterprise edition)."""
    return get_workspace_root_dir() / EXHIBITS_DIR_NAME


def pictures_root() -> Path:
    """The folder of the gallery's cached pictures, one subfolder per exhibit: `<data root>/cache/exhibits/pictures`.

    Everything in it can be made again from the exhibits.
    """
    return get_root_dir() / "cache" / "exhibits" / "pictures"


def load_json(file: Path) -> Any:
    """A JSON file's content, or None when it is missing or unreadable."""
    try:
        return json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def exhibit_folder(value: Any) -> Path | None:
    """The folder of an exhibit given its id, short code ("8737fc" or "#8737fc") or a reference text."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    root = exhibits_root()
    if EXHIBIT_ID_RE.match(text) and (root / text / "meta.json").is_file():
        return root / text
    match = _CODE_RE.match(text) or _CODE_IN_TEXT_RE.search(text)
    if not match or not root.is_dir():
        return None
    # Codes are unique; for older duplicates take the most recently changed one.
    found = [
        f for f in root.glob(f"*-{match.group(1).lower()}")
        if not f.name.startswith(".") and (f / "meta.json").is_file()  # ".deleted-*" folders are being removed
    ]
    return max(found, key=lambda f: (f / "meta.json").stat().st_mtime) if found else None
