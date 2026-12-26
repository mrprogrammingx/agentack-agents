"""SQLite store: the Milestone 4 migration (key-owned chats -> account-owned chats) and chat paging."""

import sqlite3
from contextlib import closing

import pytest

from agent.store import SCHEMA_VERSION, Store

# The chats and usage tables exactly as Milestone 3 created them (schema version 0).
M3_SCHEMA = """
CREATE TABLE chats (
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
CREATE INDEX chats_updated_at ON chats(updated_at);
CREATE TABLE usage (
    day     TEXT NOT NULL,
    kind    TEXT NOT NULL,
    subject TEXT NOT NULL,
    count   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, kind, subject)
);
"""


def m3_database(path) -> None:
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.executescript(M3_SCHEMA)
        conn.execute(
            "INSERT INTO chats (chat_id, key_hash, created_at, updated_at, messages)"
            " VALUES ('old-chat', 'keyhash', 1, 1, '[{\"role\": \"user\", \"text\": \"hi\", \"at\": 1}]')"
        )
        conn.executemany(
            "INSERT INTO usage (day, kind, subject, count) VALUES (?, ?, ?, ?)",
            [
                ("2026-12-01", "new_site", "keyhash", 2),
                ("all", "follow_up", "keyhash", 1),
                ("2026-12-01", "ip", "iphash", 3),
                ("2026-12-01", "llm_calls", "global", 40),
            ],
        )


def columns(path) -> set[str]:
    with closing(sqlite3.connect(path)) as conn:
        return {row[1] for row in conn.execute("PRAGMA table_info(chats)")}


def user_version(path) -> int:
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0]


def test_m3_database_is_migrated_by_dropping_test_chats(tmp_path):
    path = tmp_path / "db.sqlite3"
    m3_database(path)

    store = Store(path)

    assert store.get_chat("old-chat") is None  # key-owned test chats are gone
    assert "owner_hash" in columns(path) and "key_hash" not in columns(path)
    assert user_version(path) == SCHEMA_VERSION == 6
    # Per-key build counters went with them; IP and LLM-call counters are still valid and kept.
    assert store.usage("2026-12-01", "new_site", "keyhash") == 0
    assert store.usage("all", "follow_up", "keyhash") == 0
    assert store.usage("2026-12-01", "ip", "iphash") == 3
    assert store.usage("2026-12-01", "llm_calls", "global") == 40


def test_migration_runs_once(tmp_path):
    path = tmp_path / "db.sqlite3"
    m3_database(path)
    Store(path).create_chat("new-chat", "ownerhash", 5)

    Store(path)  # a restart must not delete chats made after the migration

    assert Store(path).get_chat("new-chat")["owner_hash"] == "ownerhash"


def test_fresh_database_starts_at_the_current_version(tmp_path):
    path = tmp_path / "db.sqlite3"
    Store(path)
    assert user_version(path) == SCHEMA_VERSION
    assert "owner_hash" in columns(path)


def test_list_chats_pages_without_files_or_messages(tmp_path):
    store = Store(tmp_path / "db.sqlite3")
    for n in range(3):
        store.create_chat(f"c{n}", "me", 10)  # same updated_at: chat_id breaks the tie
        store.add_message(f"c{n}", "user", f"message {n}", 10)
    store.create_chat("theirs", "them", 99)

    page, cursor = store.list_chats("me", 2)
    assert [c["chat_id"] for c in page] == ["c2", "c1"]
    assert page[0]["first_message"] == "message 2"
    assert "files" not in page[0] and "messages" not in page[0]
    rest, last = store.list_chats("me", 2, cursor)
    assert [c["chat_id"] for c in rest] == ["c0"] and last is None


@pytest.mark.parametrize("cursor", ["", "%%%", "bm90IGpzb24", "WyJhIiwiYiJd", "W3RydWUsImEiXQ"])
def test_list_chats_rejects_foreign_cursors(tmp_path, cursor):
    store = Store(tmp_path / "db.sqlite3")
    with pytest.raises(ValueError):
        store.list_chats("me", 2, cursor)


def test_version_2_database_gets_the_lead_jobs_table_and_keeps_its_chats(tmp_path, caplog):
    path = tmp_path / "db.sqlite3"
    store = Store(path)
    store.create_chat("kept", "owner", 5)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DROP TABLE lead_jobs")
        conn.execute("PRAGMA user_version = 2")
    caplog.set_level("INFO")

    store = Store(path)

    assert user_version(path) == SCHEMA_VERSION and "store.migrated version=3" in caplog.text
    assert store.get_chat("kept") is not None
    store.create_lead_job("j", "owner", 6)
    assert store.get_lead_job("j")["status"] == "queued"
