"""Tenant-local SQLite storage for authored HTML exhibits."""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing, contextmanager
from typing import TYPE_CHECKING, Any, Iterator

from jiuwenswarm.common.exhibit import locate
from jiuwenswarm.common.exhibit.store.migrate_files import import_files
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


def _metadata(meta: dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in meta.items() if k != "versions"})


@contextmanager
def _database(*, write: bool = False) -> Iterator[sqlite3.Connection]:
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
                    import_files(db, root)
                    db.execute("PRAGMA user_version = 1")
                    schema = 1
        if schema != 1:
            raise RuntimeError(f"Unsupported exhibit database schema {schema}")
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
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
    with _database(write=True) as db:
        if not db.execute("DELETE FROM exhibits WHERE id=?", (exhibit_id,)).rowcount:
            raise _missing(exhibit_id)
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
    with _database() as db:
        row = db.execute("SELECT id FROM versions WHERE prompt=? AND creation_title=?", (prompt, title)).fetchone()
        return row[0] if row else None


def save_checked_version(prepared: PreparedVersion, outline: dict[str, Any] | None) -> tuple[dict[str, Any], int]:
    """Commit the checked HTML, its metadata and layout as one operation."""
    exhibit_id = prepared.meta["id"]
    with _database(write=True) as db:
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
                if (owned and owned[0] != latest) or latest != prepared.version - 1 or base[0] != prepared.base_page:
                    raise ExhibitError("version_conflict", "The page changed during this edit. Read the latest version.")
            record = prepared.meta["versions"][-1]
            if owned:
                version = latest
                record = {**record, "version": version, "created": fresh["versions"][-1]["created"]}
                db.execute("UPDATE versions SET record=?,page=?,changed=? WHERE id=? AND number=?",
                           (json.dumps(record), prepared.page, time.time(), exhibit_id, version))
                db.execute("DELETE FROM pictures WHERE id=? AND version=?", (exhibit_id, version))
            else:
                version = latest + 1
                _insert_version(db, exhibit_id, version, prepared.page, record)
            fresh.update(prepared.changes)
            fresh["selected_version"] = version
            db.execute("UPDATE exhibits SET meta=?,changed=? WHERE id=?", (_metadata(fresh), time.time(), exhibit_id))
        db.execute("""UPDATE versions SET outline=?,prompt=?,creation_title=coalesce(creation_title,?)
                      WHERE id=? AND number=?""", (
            json.dumps(outline) if outline is not None else None, prepared.prompt, prepared.creation_title,
            exhibit_id, version,
        ))
        return _load(db, exhibit_id), version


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


def load_gallery() -> dict[str, Any]:
    with _database() as db:
        return json.loads(db.execute("SELECT state FROM gallery").fetchone()[0])


def save_gallery(state: dict[str, Any]) -> None:
    with _database(write=True) as db:
        db.execute("UPDATE gallery SET state=?", (json.dumps(state),))
