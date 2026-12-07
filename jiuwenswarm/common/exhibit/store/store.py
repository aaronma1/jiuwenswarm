"""Exhibit storage shared by the agent tool and gallery.

The local backend keeps each tenant's authored HTML and gallery state in SQLite. Both backends expose the same
functions. A checked page and its version metadata must commit together. The remote backend is reserved for a
future service.
"""

from __future__ import annotations

import importlib
from types import ModuleType

from jiuwenswarm.common.exhibit.store.base import (  # noqa: F401 - re-exported for callers
    EXHIBIT_ID_RE,
    LOCK,
    MAX_DATA_BYTES,
    ExhibitError,
    ToolFailure,
)

BACKEND = "local"

# The functions every backend provides.
FUNCTIONS = (
    # exhibit records (meta.json)
    "exists", "load_meta", "save_meta", "save_new_exhibit", "list_metas", "ids_with_code", "code_in_use",
    "delete_exhibit", "created_in_prompt", "find_draft", "stage_version", "publish_draft", "save_checked_version",
    # versions
    "load_exhibit_html", "save_new_exhibit_html", "version_head",
    # saved data
    "load_exhibit_data", "save_new_data", "data_changed",
    # outlines
    "load_exhibit_outline", "save_new_exhibit_outline",
    # gallery pictures
    "load_exhibit_thumbnail", "update_exhibit_thumbnail",
    # gallery state (gallery.json)
    "load_gallery", "save_gallery",
    # the user's hand edits in the viewer, before they become a version
    "load_exhibit_draft", "save_exhibit_draft", "delete_exhibit_draft",
    "load_draft_page", "save_new_draft_page", "delete_draft_page",
)


def load_backend(name: str) -> ModuleType:
    """A backend module (store_<name>.py)."""
    return importlib.import_module(f"{__package__}.store_{name}")


backend = load_backend(BACKEND)
globals().update({name: getattr(backend, name) for name in FUNCTIONS})
