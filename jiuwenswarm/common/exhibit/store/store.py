"""Exhibit storage: which backend keeps the exhibits, and what every backend provides.

The same contract as the Exhibit plugin's store (jwswarm-plugin-exhibit, plugin/exhibit/store/store.py), so the
built-in feature and the plugin move to a database the same way. BACKEND picks it:
    "local"   store_local.py: files under the tenant's workspace root (<workspace root>/exhibits)
    "remote"  store_remote.py: the database API (not written yet)

Both backends define every function in FUNCTIONS with the same parameters (a test checks), so the exhibit logic
(jiuwenswarm.common.exhibit.exhibits), the tool, the rail and the Gateway work with either. This module puts the
chosen backend's functions here, so callers use store.load_meta(...) and never see which backend it is. Only plain
reads and writes live in a backend: the rules (ids, titles, version numbers, page checks) stay in exhibits.py.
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
    "delete_exhibit",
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
)


def load_backend(name: str) -> ModuleType:
    """A backend module (store_<name>.py)."""
    return importlib.import_module(f"{__package__}.store_{name}")


backend = load_backend(BACKEND)
globals().update({name: getattr(backend, name) for name in FUNCTIONS})
