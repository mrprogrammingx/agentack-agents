"""SQLite storage: chats (owned by an account hash, one site each) and daily usage counters.

Never stores an AgenTack key or token, an account id, an IP address or a model prompt. A new
connection per call keeps it safe to use from the build threads.
"""

import base64
import binascii
import json
import logging
import sqlite3
from contextlib import closing
from pathlib import Path

from agent.schemas import SiteFile

log = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    chat_id      TEXT PRIMARY KEY,
    owner_hash   TEXT NOT NULL,   -- HMAC of the AgenTack account id (never the key)
    site_id      TEXT,
    site_url     TEXT,
    site_version,
    created_at   REAL NOT NULL,
    updated_at   REAL NOT NULL,
    messages     TEXT NOT NULL DEFAULT '[]',
    files        TEXT
);
CREATE INDEX IF NOT EXISTS chats_updated_at ON chats(updated_at);
CREATE INDEX IF NOT EXISTS chats_owner_updated ON chats(owner_hash, updated_at DESC, chat_id DESC);
CREATE TABLE IF NOT EXISTS usage (
    day     TEXT NOT NULL,   -- UTC date, or 'all' for lifetime counters
    kind    TEXT NOT NULL,   -- new_site, follow_up, ip, llm_calls
    subject TEXT NOT NULL,   -- an account hash, an IP hash, or 'global'
    count   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, kind, subject)
);
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            mode = conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
            if str(mode).lower() != "wal":
                # WAL lets the build threads write while requests read; refuse to run without it.
                raise RuntimeError(f"SQLite WAL mode is not available for the database (journal_mode={mode})")
            _migrate(conn)
            conn.executescript(_SCHEMA)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    # ---- chats ----------------------------------------------------------------------------

    def create_chat(self, chat_id: str, owner_hash: str, now: float) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO chats (chat_id, owner_hash, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (chat_id, owner_hash, now, now),
            )

    def list_chats(self, owner_hash: str, limit: int, cursor: str | None = None) -> tuple[list[dict], str | None]:
        """One page of an owner's chats, most recently updated first, and the cursor for the next page.

        Rows carry no files and no messages, only the first message as a title. Raises ValueError
        for a cursor this method did not make.
        """
        where, args = "owner_hash = ?", [owner_hash]
        if cursor is not None:
            updated_at, chat_id = _decode_cursor(cursor)
            where += " AND (updated_at < ? OR (updated_at = ? AND chat_id < ?))"
            args += [updated_at, updated_at, chat_id]
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT chat_id, created_at, updated_at, site_id, site_url, site_version,"
                " json_extract(messages, '$[0].text') AS first_message"
                f" FROM chats WHERE {where} ORDER BY updated_at DESC, chat_id DESC LIMIT ?",
                (*args, limit + 1),
            ).fetchall()
        chats = [dict(r) for r in rows[:limit]]
        next_cursor = _encode_cursor(chats[-1]["updated_at"], chats[-1]["chat_id"]) if len(rows) > limit else None
        return chats, next_cursor

    def get_chat(self, chat_id: str) -> dict | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
        if row is None:
            return None
        chat = dict(row)
        chat["messages"] = json.loads(chat["messages"])
        chat["files"] = [SiteFile(**f) for f in json.loads(chat["files"])] if chat["files"] else None
        return chat

    def add_message(self, chat_id: str, role: str, text: str, now: float) -> None:
        with closing(self._connect()) as conn, conn:
            row = conn.execute("SELECT messages FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
            if row is None:
                return
            messages = json.loads(row["messages"]) + [{"role": role, "text": text, "at": now}]
            conn.execute(
                "UPDATE chats SET messages = ?, updated_at = ? WHERE chat_id = ?",
                (json.dumps(messages), now, chat_id),
            )

    def set_site(
        self,
        chat_id: str,
        *,
        now: float,
        url: str,
        site_id: str | None = None,
        version=None,
        files: list[SiteFile] | None = None,
    ) -> None:
        """Record a publish (site_id, version, files) or a rename (url only)."""
        sets, args = ["site_url = ?", "updated_at = ?"], [url, now]
        if site_id is not None:
            sets.append("site_id = ?")
            args.append(site_id)
        if version is not None:
            sets.append("site_version = ?")
            args.append(version)
        if files is not None:
            sets.append("files = ?")
            args.append(json.dumps([f.model_dump() for f in files]))
        with closing(self._connect()) as conn, conn:
            conn.execute(f"UPDATE chats SET {', '.join(sets)} WHERE chat_id = ?", (*args, chat_id))

    def delete_chats_before(self, cutoff: float) -> int:
        """Delete chats not updated since `cutoff` (retention)."""
        with closing(self._connect()) as conn, conn:
            return conn.execute("DELETE FROM chats WHERE updated_at < ?", (cutoff,)).rowcount

    # ---- usage counters -------------------------------------------------------------------

    def usage(self, day: str, kind: str, subject: str) -> int:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT count FROM usage WHERE day = ? AND kind = ? AND subject = ?", (day, kind, subject)
            ).fetchone()
        return int(row["count"]) if row else 0

    def increment(self, day: str, kind: str, subject: str, by: int = 1) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO usage (day, kind, subject, count) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (day, kind, subject) DO UPDATE SET count = count + excluded.count",
                (day, kind, subject, by),
            )

    def delete_usage_before(self, day: str) -> int:
        """Drop daily counters older than `day` (lifetime 'all' counters are kept)."""
        with closing(self._connect()) as conn, conn:
            return conn.execute("DELETE FROM usage WHERE day <> 'all' AND day < ?", (day,)).rowcount


# ---- schema versions ---------------------------------------------------------------------------

SCHEMA_VERSION = 1


def _migrate(conn: sqlite3.Connection) -> None:
    """Bring an older database up to SCHEMA_VERSION. Runs before _SCHEMA, in one transaction.

    0 -> 1: chats moved from "owned by a key" (key_hash) to "owned by an account" (owner_hash).
    A key hash can't be turned into an account hash without the key itself, and the only chats
    so far are operators' test chats from the internal-only service, so they are deleted, along
    with the per-key build counters (new_site, follow_up). IP and LLM-call counters stay valid.
    """
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    columns = {row[1] for row in conn.execute("PRAGMA table_info(chats)")}
    if version >= 1 or "key_hash" not in columns:
        return
    with conn:
        chats = conn.execute("DELETE FROM chats").rowcount
        conn.execute("DELETE FROM usage WHERE kind IN ('new_site', 'follow_up')")
        conn.execute("ALTER TABLE chats RENAME COLUMN key_hash TO owner_hash")
        conn.execute("PRAGMA user_version = 1")
    log.info("store.migrated version=1 chats_deleted=%d", chats)


def _encode_cursor(updated_at: float, chat_id: str) -> str:
    raw = json.dumps([updated_at, chat_id], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[float, str]:
    try:
        updated_at, chat_id = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    except (ValueError, TypeError, binascii.Error):
        raise ValueError("bad cursor") from None
    if not isinstance(updated_at, (int, float)) or isinstance(updated_at, bool) or not isinstance(chat_id, str):
        raise ValueError("bad cursor")
    return float(updated_at), chat_id
