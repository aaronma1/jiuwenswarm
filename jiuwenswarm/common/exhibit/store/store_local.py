"""Tenant-local SQLite storage for authored HTML exhibits."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from dataclasses import asdict
from typing import TYPE_CHECKING, Any, Iterator

from jiuwenswarm.common.exhibit import locate
from jiuwenswarm.common.exhibit.store.base import EXHIBIT_ID_RE, LOCK, MAX_DATA_BYTES, ExhibitError

if TYPE_CHECKING:
    from jiuwenswarm.common.exhibit.exhibits import PreparedVersion

_SCHEMA = (
    """CREATE TABLE exhibits (
        id TEXT PRIMARY KEY, meta TEXT NOT NULL, changed REAL NOT NULL,
        data TEXT NOT NULL DEFAULT '{}', data_changed REAL)""",
    """CREATE TABLE versions (
        id TEXT NOT NULL REFERENCES exhibits(id) ON DELETE CASCADE, number INTEGER NOT NULL,
        record TEXT NOT NULL, page TEXT NOT NULL, changed REAL NOT NULL, outline TEXT,
        prompt TEXT, creation_title TEXT, PRIMARY KEY(id, number),
        UNIQUE(id, prompt), UNIQUE(prompt, creation_title))""",
    """CREATE TABLE pictures (
        id TEXT NOT NULL REFERENCES exhibits(id) ON DELETE CASCADE, dark INTEGER NOT NULL,
        version INTEGER NOT NULL, build TEXT NOT NULL, png BLOB NOT NULL, made REAL NOT NULL,
        PRIMARY KEY(id, dark))""",
    "CREATE TABLE gallery (singleton INTEGER PRIMARY KEY CHECK(singleton = 1), state TEXT NOT NULL)",
)


_DRAFTS = """CREATE TABLE IF NOT EXISTS drafts (
    prompt TEXT NOT NULL, id TEXT NOT NULL, creation_title TEXT, revision TEXT NOT NULL,
    prepared TEXT NOT NULL, outline TEXT, ready INTEGER NOT NULL, changed REAL NOT NULL,
    PRIMARY KEY(prompt,id), UNIQUE(prompt,creation_title))"""


# The user's hand edits in the viewer that aren't a version yet (exhibits.py, "the user's hand edits"): per exhibit, the
# draft's record (the visit, its heartbeat, which page is current and which undo and redo go back to) and its pages.
# Not the agent's per-prompt drafts above. Removed with the exhibit.
_HAND_EDITS = (
    """CREATE TABLE IF NOT EXISTS hand_edits (
        id TEXT PRIMARY KEY REFERENCES exhibits(id) ON DELETE CASCADE, record TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS hand_edit_pages (
        id TEXT NOT NULL REFERENCES exhibits(id) ON DELETE CASCADE, number INTEGER NOT NULL, page TEXT NOT NULL,
        PRIMARY KEY(id, number))""",
)


def _metadata(meta: dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in meta.items() if k != "versions"})


@contextmanager
def _database(*, write: bool = False, drafts: bool = False, hand_edits: bool = False) -> Iterator[sqlite3.Connection]:
    root = locate.exhibits_root()
    root.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / "exhibits.sqlite3", timeout=30)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        schema = db.execute("PRAGMA user_version").fetchone()[0]
        if schema == 0:
            with LOCK, db:
                db.execute("BEGIN IMMEDIATE")
                schema = db.execute("PRAGMA user_version").fetchone()[0]
                if schema == 0:
                    for statement in _SCHEMA:
                        db.execute(statement)
                    db.execute("INSERT INTO gallery VALUES (1,'{}')")
                    db.execute("PRAGMA user_version = 1")
                    schema = 1
        if schema != 1:
            raise RuntimeError(f"Unsupported exhibit database schema {schema}")
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if drafts:
                db.execute(_DRAFTS)
            if hand_edits:
                for statement in _HAND_EDITS:
                    db.execute(statement)
            yield db


def _check_id(exhibit_id: Any) -> None:
    if not isinstance(exhibit_id, str) or not EXHIBIT_ID_RE.fullmatch(exhibit_id):
        raise ExhibitError("invalid_exhibit_id", "exhibit_id must be an id returned by the exhibit tool.")


def _missing(exhibit_id: str) -> ExhibitError:
    return ExhibitError("exhibit_not_found", f"No exhibit with id {exhibit_id}. To make a new exhibit, leave "
                       "exhibit_id out; the tool creates the id. To find an existing one, use action list.")


def _load(db: sqlite3.Connection, exhibit_id: str) -> dict[str, Any]:
    _check_id(exhibit_id)
    row = db.execute("SELECT meta FROM exhibits WHERE id=?", (exhibit_id,)).fetchone()
    if not row:
        raise _missing(exhibit_id)
    records = db.execute("SELECT record FROM versions WHERE id=? ORDER BY number", (exhibit_id,))
    return {**json.loads(row[0]), "versions": [json.loads(item[0]) for item in records]}


def exists(exhibit_id: Any) -> bool:
    if not isinstance(exhibit_id, str) or not EXHIBIT_ID_RE.fullmatch(exhibit_id):
        return False
    with _database() as db:
        return db.execute("SELECT 1 FROM exhibits WHERE id=?", (exhibit_id,)).fetchone() is not None


def load_meta(exhibit_id: Any) -> dict[str, Any]:
    with _database() as db:
        return _load(db, exhibit_id)


def save_meta(meta: dict[str, Any]) -> None:
    _check_id(meta["id"])
    with _database(write=True) as db:
        if not db.execute("UPDATE exhibits SET meta=?,changed=? WHERE id=?",
                          (_metadata(meta), time.time(), meta["id"])).rowcount:
            raise _missing(meta["id"])


def _insert_version(db: sqlite3.Connection, exhibit_id: str, version: int, page: str, record: dict[str, Any]) -> None:
    db.execute("INSERT INTO versions(id,number,page,record,changed) VALUES (?,?,?,?,?)",
               (exhibit_id, version, page, json.dumps({**record, "version": version}), time.time()))


def _create(db: sqlite3.Connection, meta: dict[str, Any], page: str) -> None:
    _check_id(meta["id"])
    db.execute("INSERT INTO exhibits(id,meta,changed) VALUES (?,?,?)", (meta["id"], _metadata(meta), time.time()))
    _insert_version(db, meta["id"], 1, page, meta["versions"][0])


def save_new_exhibit(meta: dict[str, Any], page: str) -> None:
    with _database(write=True) as db:
        try:
            _create(db, meta, page)
        except sqlite3.IntegrityError as exc:
            raise FileExistsError(meta["id"]) from exc


def list_metas() -> list[dict[str, Any]]:
    with _database() as db:
        metas = {row["id"]: {**json.loads(row["meta"]), "versions": []}
                 for row in db.execute("SELECT id,meta FROM exhibits ORDER BY json_extract(meta,'$.created') DESC, rowid DESC")}
        for row in db.execute("SELECT id,record FROM versions ORDER BY id,number"):
            metas[row["id"]]["versions"].append(json.loads(row["record"]))
        return list(metas.values())


def ids_with_code(code: str) -> list[str]:
    with _database() as db:
        return [row[0] for row in db.execute("SELECT id FROM exhibits WHERE substr(id,-?)=? ORDER BY changed DESC",
                                             (len(code) + 1, "-" + code.lower()))]


def code_in_use(code: str) -> bool:
    return bool(ids_with_code(code))


def delete_exhibit(exhibit_id: str) -> None:
    _check_id(exhibit_id)
    with _database(write=True, drafts=True) as db:
        if not db.execute("DELETE FROM exhibits WHERE id=?", (exhibit_id,)).rowcount:
            raise _missing(exhibit_id)
        db.execute("DELETE FROM drafts WHERE id=?", (exhibit_id,))
        state = json.loads(db.execute("SELECT state FROM gallery").fetchone()[0])
        if exhibit_id in (state.get("pinned") or []):
            state["pinned"] = [i for i in state["pinned"] if i != exhibit_id]
            db.execute("UPDATE gallery SET state=?", (json.dumps(state),))


def load_exhibit_html(exhibit_id: str, version: int) -> str:
    with _database() as db:
        row = db.execute("SELECT page FROM versions WHERE id=? AND number=?", (exhibit_id, version)).fetchone()
        if not row:
            raise FileNotFoundError(f"{exhibit_id} v{version}")
        return row[0]


def save_new_exhibit_html(exhibit_id: str, version: int, page: str, record: dict[str, Any]) -> None:
    with _database(write=True) as db:
        try:
            _insert_version(db, exhibit_id, version, page, record)
        except sqlite3.IntegrityError as exc:
            if not db.execute("SELECT 1 FROM exhibits WHERE id=?", (exhibit_id,)).fetchone():
                raise _missing(exhibit_id) from exc
            raise FileExistsError(f"{exhibit_id} v{version}") from exc


def version_head(exhibit_id: str, version: int, size: int) -> tuple[float, str]:
    with _database() as db:
        row = db.execute("SELECT changed,substr(CAST(page AS BLOB),1,?) FROM versions WHERE id=? AND number=?",
                         (size, exhibit_id, version)).fetchone()
        if not row:
            raise FileNotFoundError(f"{exhibit_id} v{version}")
        return row[0], row[1].decode("utf-8", "ignore")


def created_in_prompt(prompt: str, title: str) -> str | None:
    with _database(drafts=True) as db:
        row = db.execute("""SELECT id FROM drafts WHERE prompt=? AND creation_title=?
                            UNION ALL SELECT id FROM versions WHERE prompt=? AND creation_title=? LIMIT 1""",
                         (prompt, title, prompt, title)).fetchone()
        return row[0] if row else None


def save_checked_version(prepared: PreparedVersion, outline: dict[str, Any] | None) -> tuple[dict[str, Any], int]:
    """Commit the checked HTML, its metadata and layout as one operation."""
    with _database(write=True) as db:
        return _commit(db, prepared, outline)


def _commit(db: sqlite3.Connection, prepared: PreparedVersion, outline: dict | None) -> tuple[dict, int]:
    exhibit_id = prepared.meta["id"]
    if prepared.new:
        if prepared.prompt and db.execute("SELECT 1 FROM versions WHERE prompt=? AND creation_title=?",
                                          (prepared.prompt, prepared.creation_title)).fetchone():
            raise ExhibitError("version_conflict", "This creation finished during the page check. Retry show.")
        _create(db, prepared.meta, prepared.page)
        version = 1
    else:
        fresh = _load(db, exhibit_id)
        latest = len(fresh["versions"])
        owned = db.execute("SELECT number FROM versions WHERE id=? AND prompt=?",
                           (exhibit_id, prepared.prompt)).fetchone()
        if prepared.prompt and latest:
            base = db.execute("SELECT page FROM versions WHERE id=? AND number=?", (exhibit_id, latest)).fetchone()
            if owned or latest != prepared.version - 1 or base[0] != prepared.base_page:
                raise ExhibitError("version_conflict", "The page changed during this edit. Read the latest version.")
            if base[0] == prepared.page and fresh["title"] == prepared.meta["title"]:
                raise ExhibitError("no_change", "The final page matches the published version. Nothing was saved.")
        version = latest + 1
        _insert_version(db, exhibit_id, version, prepared.page, prepared.meta["versions"][-1])
        fresh.update(prepared.changes)
        fresh["selected_version"] = version
        db.execute("UPDATE exhibits SET meta=?,changed=? WHERE id=?", (_metadata(fresh), time.time(), exhibit_id))
    db.execute("""UPDATE versions SET outline=?,prompt=?,creation_title=coalesce(creation_title,?)
                  WHERE id=? AND number=?""", (
        json.dumps(outline) if outline is not None else None, prepared.prompt, prepared.creation_title,
        exhibit_id, version,
    ))
    return _load(db, exhibit_id), version


def find_draft(prompt: str, exhibit_id: str | None, title: str | None, *, checkout: bool = False) -> dict | None:
    """Get this prompt's candidate. Checking it out invalidates previous publication tokens."""
    with _database(write=checkout, drafts=True) as db:
        if exhibit_id:
            row = db.execute("SELECT * FROM drafts WHERE prompt=? AND (id=? OR substr(id,-7)=?)",
                             (prompt, exhibit_id, "-" + exhibit_id)).fetchone()
        elif title:
            row = db.execute("SELECT * FROM drafts WHERE prompt=? AND creation_title=?", (prompt, title)).fetchone()
        else:
            row = db.execute("SELECT * FROM drafts WHERE prompt=? ORDER BY changed DESC LIMIT 1", (prompt,)).fetchone()
        if not row:
            return None
        revision = row["revision"]
        if checkout:
            revision = uuid.uuid4().hex
            db.execute("UPDATE drafts SET revision=?,ready=0 WHERE prompt=? AND id=?", (revision, prompt, row["id"]))
        return {"prepared": json.loads(row["prepared"]), "revision": revision,
                "outline": json.loads(row["outline"]) if row["outline"] else None}


def stage_version(prepared: PreparedVersion, outline: dict | None, previous: str | None) -> str:
    """Store a checked candidate privately until its owner publishes it."""
    key = prepared.meta["id"]
    token = uuid.uuid4().hex
    payload = json.dumps(asdict(prepared))
    layout = json.dumps(outline) if outline is not None else None
    with _database(write=True, drafts=True) as db:
        if not prepared.new and not db.execute("SELECT 1 FROM exhibits WHERE id=?", (key,)).fetchone():
            raise _missing(key)
        if db.execute("SELECT 1 FROM versions WHERE id=? AND prompt=?", (key, prepared.prompt)).fetchone():
            raise ExhibitError("already_published", "This exhibit already has its final version for this prompt.")
        if previous:
            if db.execute("""UPDATE drafts SET prepared=?,outline=?,revision=?,changed=?,ready=1
                             WHERE prompt=? AND id=? AND revision=?""",
                          (payload, layout, token, time.time(), prepared.prompt, key, previous)).rowcount:
                return token
        else:
            # Interrupted requests can leave private drafts. Reclaim abandoned candidates after 30 days.
            db.execute("DELETE FROM drafts WHERE changed < ?", (time.time() - 30 * 86400,))
            try:
                db.execute("INSERT INTO drafts VALUES (?,?,?,?,?,?,1,?)",
                           (prepared.prompt, key, prepared.creation_title, token, payload, layout, time.time()))
                return token
            except sqlite3.IntegrityError:
                pass
        raise ExhibitError("version_conflict", "A concurrent show changed this draft. Read it and retry.")


def publish_draft(prompt: str, exhibit_id: str, revision: str) -> tuple[dict, int]:
    """Promote the requested checked draft in one transaction. Replays return the same version."""
    from jiuwenswarm.common.exhibit.exhibits import PreparedVersion

    with _database(write=True, drafts=True) as db:
        lookup = (prompt, exhibit_id, "-" + exhibit_id)
        saved = db.execute("SELECT id,number FROM versions WHERE prompt=? AND (id=? OR substr(id,-7)=?)",
                           lookup).fetchone()
        if saved:
            # A short-code publication from an earlier development build could leave its draft behind.
            db.execute("DELETE FROM drafts WHERE prompt=? AND id=?", (prompt, saved["id"]))
            return _load(db, saved["id"]), saved["number"]
        row = db.execute("SELECT * FROM drafts WHERE prompt=? AND (id=? OR substr(id,-7)=?)",
                         lookup).fetchone()
        if not row or not row["ready"] or row["revision"] != revision:
            raise ExhibitError("draft_not_ready", "Publish the draft_id from the latest successful show for this exhibit.")
        prepared = PreparedVersion(**json.loads(row["prepared"]))
        failure = None
        try:
            result = _commit(db, prepared, json.loads(row["outline"]) if row["outline"] else None)
        except ExhibitError as exc:
            if exc.error_code not in ("version_conflict", "no_change", "exhibit_not_found"):
                raise
            failure = exc
        db.execute("DELETE FROM drafts WHERE prompt=? AND id=?", (prompt, row["id"]))
    if failure:
        raise failure
    return result


def load_exhibit_data(exhibit_id: str) -> dict[str, Any]:
    with _database() as db:
        row = db.execute("SELECT data FROM exhibits WHERE id=?", (exhibit_id,)).fetchone()
        return json.loads(row[0]) if row else {}


def save_new_data(exhibit_id: str, op: Any, key: Any = None, value: Any = None) -> dict[str, Any]:
    with _database(write=True) as db:
        row = db.execute("SELECT data FROM exhibits WHERE id=?", (exhibit_id,)).fetchone()
        if not row:
            raise _missing(exhibit_id)
        data = json.loads(row[0])
        if op == "set":
            data[key] = value
        elif op == "delete":
            data.pop(key, None)
        elif op == "clear":
            data.clear()
        else:
            raise ExhibitError("invalid_input", "op must be set, delete or clear.")
        payload = json.dumps(data, ensure_ascii=False)
        if len(payload.encode("utf-8")) > MAX_DATA_BYTES:
            raise ExhibitError("too_large", "Saved data for this exhibit would be over 1 MB.")
        db.execute("UPDATE exhibits SET data=?,data_changed=? WHERE id=?", (payload, time.time(), exhibit_id))
        return data


def data_changed(exhibit_id: str) -> float | None:
    with _database() as db:
        row = db.execute("SELECT data_changed FROM exhibits WHERE id=?", (exhibit_id,)).fetchone()
        return row[0] if row else None


def load_exhibit_outline(exhibit_id: str, version: int) -> Any:
    with _database() as db:
        row = db.execute("SELECT outline FROM versions WHERE id=? AND number=?", (exhibit_id, version)).fetchone()
        return json.loads(row[0]) if row and row[0] is not None else None


def save_new_exhibit_outline(exhibit_id: str, version: int, record: dict[str, Any]) -> None:
    with _database(write=True) as db:
        db.execute("UPDATE versions SET outline=? WHERE id=? AND number=?", (json.dumps(record), exhibit_id, version))


def load_exhibit_thumbnail(exhibit_id: str, dark: bool) -> dict[str, Any] | None:
    with _database() as db:
        row = db.execute("SELECT version,build,png,made FROM pictures WHERE id=? AND dark=?",
                         (exhibit_id, dark)).fetchone()
        return dict(row) if row else None


def update_exhibit_thumbnail(exhibit_id: str, version: int, dark: bool, build: str, png: bytes) -> None:
    with _database(write=True) as db:
        if not db.execute("SELECT 1 FROM exhibits WHERE id=?", (exhibit_id,)).fetchone():
            raise _missing(exhibit_id)
        db.execute("INSERT OR REPLACE INTO pictures VALUES (?,?,?,?,?,?)",
                   (exhibit_id, dark, version, build, png, time.time()))


# ---------------------------------------------------------------- the user's draft (hand edits in the viewer)
#
# The tables are created by the first write. Reads don't create them: creating takes the write lock, which a read
# would then wait up to 30 s for behind any writer.


def _hand_edit_tables(db: sqlite3.Connection) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='hand_edit_pages'").fetchone() is not None


def load_exhibit_draft(exhibit_id: str) -> dict[str, Any] | None:
    """The draft's record as saved, or None if there's none or it can't be read."""
    with _database() as db:
        row = db.execute("SELECT record FROM hand_edits WHERE id=?", (exhibit_id,)).fetchone() if _hand_edit_tables(db) else None
    try:
        record = json.loads(row[0]) if row else None
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def save_exhibit_draft(exhibit_id: str, record: dict[str, Any]) -> None:
    _check_id(exhibit_id)
    with _database(write=True, hand_edits=True) as db:
        try:
            db.execute("INSERT OR REPLACE INTO hand_edits VALUES (?,?)", (exhibit_id, json.dumps(record)))
        except sqlite3.IntegrityError as exc:
            raise _missing(exhibit_id) from exc


def delete_exhibit_draft(exhibit_id: str) -> None:
    """Remove the draft and its pages. Nothing there is fine."""
    with _database(write=True, hand_edits=True) as db:
        db.execute("DELETE FROM hand_edits WHERE id=?", (exhibit_id,))
        db.execute("DELETE FROM hand_edit_pages WHERE id=?", (exhibit_id,))


def load_draft_page(exhibit_id: str, number: int) -> str:
    """A page of the draft. Raises OSError (FileNotFoundError) if there's none."""
    with _database() as db:
        row = (db.execute("SELECT page FROM hand_edit_pages WHERE id=? AND number=?", (exhibit_id, number)).fetchone()
               if _hand_edit_tables(db) else None)
    if not row:
        raise FileNotFoundError(f"{exhibit_id} draft page {number}")
    return row[0]


def save_new_draft_page(exhibit_id: str, number: int, page: str) -> None:
    """Keep a page of the draft. Refused (FileExistsError) if that page exists: a draft page is never replaced."""
    _check_id(exhibit_id)
    with _database(write=True, hand_edits=True) as db:
        try:
            db.execute("INSERT INTO hand_edit_pages VALUES (?,?,?)", (exhibit_id, number, page))
        except sqlite3.IntegrityError as exc:
            if not db.execute("SELECT 1 FROM exhibits WHERE id=?", (exhibit_id,)).fetchone():
                raise _missing(exhibit_id) from exc
            raise FileExistsError(f"{exhibit_id} draft page {number}") from exc


def delete_draft_page(exhibit_id: str, number: int) -> None:
    with _database(write=True, hand_edits=True) as db:
        db.execute("DELETE FROM hand_edit_pages WHERE id=? AND number=?", (exhibit_id, number))


def load_gallery() -> dict[str, Any]:
    with _database() as db:
        return json.loads(db.execute("SELECT state FROM gallery").fetchone()[0])


def save_gallery(state: dict[str, Any]) -> None:
    with _database(write=True) as db:
        db.execute("UPDATE gallery SET state=?", (json.dumps(state),))