"""SQLite storage: chats (owned by a key hash, one site each) and daily usage counters.

Never stores an AgenTack key, an IP address or a model prompt. A new connection per call keeps
it safe to use from the build threads.
"""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from agent.schemas import SiteFile

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    chat_id      TEXT PRIMARY KEY,
    key_hash     TEXT NOT NULL,
    site_id      TEXT,
    site_url     TEXT,
    site_version,
    created_at   REAL NOT NULL,
    updated_at   REAL NOT NULL,
    messages     TEXT NOT NULL DEFAULT '[]',
    files        TEXT
);
CREATE INDEX IF NOT EXISTS chats_updated_at ON chats(updated_at);
CREATE TABLE IF NOT EXISTS usage (
    day     TEXT NOT NULL,   -- UTC date, or 'all' for lifetime counters
    kind    TEXT NOT NULL,   -- new_site, follow_up, ip, llm_calls
    subject TEXT NOT NULL,   -- a key hash, an IP hash, or 'global'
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
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    # ---- chats ----------------------------------------------------------------------------

    def create_chat(self, chat_id: str, key_hash: str, now: float) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO chats (chat_id, key_hash, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (chat_id, key_hash, now, now),
            )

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
