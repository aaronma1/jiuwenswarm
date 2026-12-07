"""Exhibit storage, remote backend: the database API. Not written yet; picked in store.py.

Same functions and parameters as store_local.py (a test checks), and as the Exhibit plugin's store_remote.py. Each
one names the request it maps to:

    exhibits/                        GET (every exhibit's meta.json)
      {exhibit_id}/                  CREATE, DELETE
        meta.json                    GET, PUT
        data.json                    GET, PUT (key, all), DELETE (key, all)
        thumbnail-light.png          GET, PUT
        thumbnail-dark.png           GET, PUT
        versions/{n}/                CREATE
          page.html                  GET
          meta.json                  GET
          outline.json               GET
        draft/                       DELETE
          draft.json                 GET, PUT
          {n}.html                   GET, CREATE, DELETE
    gallery.json                     GET, PUT

CREATE writes only if nothing is there yet: the server refuses an id or version number that exists. The server has
no other rules; exhibits.py keeps them. Errors the agent should see are raised as ExhibitError, as store_local.py does.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from jiuwenswarm.common.exhibit.exhibits import PreparedVersion

API_URL = ""  # the database API's address


def _todo(request: str):
    raise NotImplementedError(f"store_remote: {request} isn't written yet. Set BACKEND = \"local\" in store.py.")


# ---------------------------------------------------------------- exhibit records (meta.json)


def exists(exhibit_id: Any) -> bool:
    """Whether there is an exhibit with this id. GET exhibits/{id}/meta.json (found or not)."""
    _todo("exists")


def load_meta(exhibit_id: Any) -> dict[str, Any]:
    """The exhibit's record, with "versions": its versions' records, oldest first.
    GET exhibits/{id}/meta.json, and each versions/{n}/meta.json. ExhibitError("exhibit_not_found", ...) if none."""
    _todo("load_meta")


def save_meta(meta: dict[str, Any]) -> None:
    """Save the exhibit's own record, without "versions". PUT exhibits/{id}/meta.json."""
    _todo("save_meta")


def save_new_exhibit(meta: dict[str, Any], page: str) -> None:
    """Store a new exhibit: CREATE exhibits/{id}/ with meta.json and versions/1/ (page.html, meta.json from
    meta["versions"][0])."""
    _todo("save_new_exhibit")


def list_metas() -> list[dict[str, Any]]:
    """Every exhibit's record (with its versions), newest created first. GET exhibits/."""
    _todo("list_metas")


def ids_with_code(code: str) -> list[str]:
    """Ids of the exhibits whose id ends in this short code, most recently changed first. GET exhibits/, filtered."""
    _todo("ids_with_code")


def code_in_use(code: str) -> bool:
    """Whether any exhibit id ends in this short code. GET exhibits/, filtered."""
    _todo("code_in_use")


def delete_exhibit(exhibit_id: str) -> None:
    """Remove the exhibit and everything kept for it. DELETE exhibits/{id}/."""
    _todo("delete_exhibit")


# ---------------------------------------------------------------- versions


def load_exhibit_html(exhibit_id: str, version: int) -> str:
    """A version's page. GET exhibits/{id}/versions/{n}/page.html. OSError if there's none."""
    _todo("load_exhibit_html")


def save_new_exhibit_html(exhibit_id: str, version: int, page: str, record: dict[str, Any]) -> None:
    """Create a version: CREATE exhibits/{id}/versions/{n}/ with page.html and meta.json (record).
    FileExistsError if the version exists."""
    _todo("save_new_exhibit_html")


def version_head(exhibit_id: str, version: int, size: int) -> tuple[float, str]:
    """When a version was saved and the first size characters of its page.
    GET exhibits/{id}/versions/{n}/page.html (and its meta.json's created). OSError if there's none."""
    _todo("version_head")


# ---------------------------------------------------------------- saved data (data.json)


def load_exhibit_data(exhibit_id: str) -> dict[str, Any]:
    """The saved data, {} if none. GET exhibits/{id}/data.json."""
    _todo("load_exhibit_data")


def save_new_data(exhibit_id: str, op: Any, key: Any = None, value: Any = None) -> dict[str, Any]:
    """Change the saved data and return it as saved: op set (PUT data.json key), delete (DELETE key) or clear
    (DELETE all). ExhibitError("too_large", ...) if it would be over MAX_DATA_BYTES."""
    _todo("save_new_data")


def data_changed(exhibit_id: str) -> float | None:
    """When the saved data last changed (a timestamp), None if never. From GET exhibits/{id}/data.json."""
    _todo("data_changed")


# ---------------------------------------------------------------- outlines


def load_exhibit_outline(exhibit_id: str, version: int) -> Any:
    """The stored {"build", "outline"} of a version, None if there's none. GET exhibits/{id}/versions/{n}/outline.json."""
    _todo("load_exhibit_outline")


def save_new_exhibit_outline(exhibit_id: str, version: int, record: dict[str, Any]) -> None:
    """Store a version's outline. PUT exhibits/{id}/versions/{n}/outline.json (show saves it right after the
    version; read fills one in for a version that has none)."""
    _todo("save_new_exhibit_outline")


# ---------------------------------------------------------------- gallery pictures


def load_exhibit_thumbnail(exhibit_id: str, dark: bool) -> dict[str, Any] | None:
    """The exhibit's picture in a colour scheme: {"png", "version", "build", "made"}, or None.
    GET exhibits/{id}/thumbnail-light.png or thumbnail-dark.png (version, build and made with it)."""
    _todo("load_exhibit_thumbnail")


def update_exhibit_thumbnail(exhibit_id: str, version: int, dark: bool, build: str, png: bytes) -> None:
    """Keep a new picture in place of the older one. PUT exhibits/{id}/thumbnail-light.png or thumbnail-dark.png."""
    _todo("update_exhibit_thumbnail")


# ---------------------------------------------------------------- the user's draft (hand edits in the viewer)


def load_exhibit_draft(exhibit_id: str) -> dict[str, Any] | None:
    """The draft's record, None if there's none. GET exhibits/{id}/draft/draft.json."""
    _todo("load_exhibit_draft")


def save_exhibit_draft(exhibit_id: str, record: dict[str, Any]) -> None:
    """PUT exhibits/{id}/draft/draft.json."""
    _todo("save_exhibit_draft")


def delete_exhibit_draft(exhibit_id: str) -> None:
    """Remove the draft and its pages. DELETE exhibits/{id}/draft/ (nothing there is fine)."""
    _todo("delete_exhibit_draft")


def load_draft_page(exhibit_id: str, number: int) -> str:
    """A page of the draft. GET exhibits/{id}/draft/{n}.html. OSError if there's none."""
    _todo("load_draft_page")


def save_new_draft_page(exhibit_id: str, number: int, page: str) -> None:
    """Keep a page of the draft. CREATE exhibits/{id}/draft/{n}.html. FileExistsError if it exists."""
    _todo("save_new_draft_page")


def delete_draft_page(exhibit_id: str, number: int) -> None:
    """DELETE exhibits/{id}/draft/{n}.html (nothing there is fine)."""
    _todo("delete_draft_page")


# ---------------------------------------------------------------- gallery state (gallery.json)


def load_gallery() -> dict[str, Any]:
    """{"pinned": [...]}, {} if none. GET gallery.json."""
    _todo("load_gallery")


def save_gallery(state: dict[str, Any]) -> None:
    """PUT gallery.json."""
    _todo("save_gallery")


def created_in_prompt(prompt: str, title: str) -> str | None:
    _todo("created_in_prompt")


def save_checked_version(prepared: PreparedVersion, outline: dict[str, Any] | None) -> tuple[dict[str, Any], int]:
    _todo("save_checked_version")


def find_draft(prompt: str, exhibit_id: str | None, title: str | None, *, checkout: bool = False) -> dict | None:
    _todo("find_draft")


def stage_version(prepared: PreparedVersion, outline: dict | None, previous: str | None) -> str:
    _todo("stage_version")


def publish_draft(prompt: str, exhibit_id: str, revision: str) -> tuple[dict, int]:
    _todo("publish_draft")
