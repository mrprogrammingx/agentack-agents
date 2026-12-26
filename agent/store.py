"""SQLite storage: chats (owned by an account hash, one site each), drafts and daily usage counters.

A chat may wait for answers (`pending`: the draft plan, the questions and the person's images) and
keeps the Builder's list of made-up details for the next follow-up. A draft is the latest build
round's files of a chat, served as a preview until it is published, refused or replaced.

A lead job (agent/leads/) keeps its status, how the request was understood and, once done, its CSV,
until AGENT_LEADS_RETENTION_HOURS after it finished; never the request itself.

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

from agent import prices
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
    files        TEXT,
    pending      TEXT,            -- JSON while waiting for answers: plan, questions, request, images
    made_up      TEXT,            -- JSON: the made-up details of the published site
    owner_edits  TEXT             -- JSON: what the owner changed on the site outside the chat (agent/owner_edits.py)
);
CREATE INDEX IF NOT EXISTS chats_updated_at ON chats(updated_at);
CREATE INDEX IF NOT EXISTS chats_owner_updated ON chats(owner_hash, updated_at DESC, chat_id DESC);
CREATE TABLE IF NOT EXISTS drafts (
    chat_id    TEXT PRIMARY KEY,
    round      INTEGER NOT NULL,
    files      TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS usage (
    day     TEXT NOT NULL,   -- UTC date, or 'all' for lifetime counters
    kind    TEXT NOT NULL,   -- new_site, follow_up, ip, plan, plan_ip, llm_calls, lead_job, lead_llm_calls
    subject TEXT NOT NULL,   -- an account hash, an IP hash, or 'global'
    count   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, kind, subject)
);
CREATE TABLE IF NOT EXISTS ledger (
    build_id    TEXT NOT NULL,   -- one row per build and model
    model       TEXT NOT NULL,
    at          REAL NOT NULL,
    owner_hash  TEXT NOT NULL,   -- HMAC of the AgenTack account id, like chats
    kind        TEXT NOT NULL,   -- new, follow_up
    outcome     TEXT NOT NULL,   -- published, questions, refused, failed, error
    calls       INTEGER NOT NULL,
    input       INTEGER NOT NULL,
    output      INTEGER NOT NULL,
    cache_read  INTEGER NOT NULL,
    cache_write INTEGER NOT NULL,
    cost_micros INTEGER,         -- estimated, millionths of a US dollar; NULL: no price for the model
    PRIMARY KEY (build_id, model)
);
CREATE INDEX IF NOT EXISTS ledger_at ON ledger(at);
CREATE INDEX IF NOT EXISTS ledger_owner ON ledger(owner_hash, at);
CREATE TABLE IF NOT EXISTS lead_jobs (
    job_id      TEXT PRIMARY KEY,
    owner_hash  TEXT NOT NULL,   -- HMAC of the AgenTack account id, like chats
    status      TEXT NOT NULL,   -- queued, running, done, failed
    stage       TEXT,
    error       TEXT,            -- the failure code
    created_at  REAL NOT NULL,
    finished_at REAL,
    info        TEXT NOT NULL DEFAULT '{}',  -- JSON: searched, ignored, notes, counts (never the request)
    csv         BLOB             -- gzip of the CSV; only once done
);
CREATE TABLE IF NOT EXISTS credit_settlements (
    request_id  TEXT PRIMARY KEY,  -- the reservation's random id; nothing about the person
    outcome     TEXT NOT NULL,     -- charged, failed, cancelled, questions
    cost_micros INTEGER,           -- the run's model cost, millionths of a US dollar; NULL: unknown
    reserved_at REAL NOT NULL,
    attempts    INTEGER NOT NULL DEFAULT 0,
    next_at     REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS deletion_marks (
    kind     TEXT NOT NULL,     -- site, account: what AgenTack calls deleted while its chats are still here
    subject  TEXT NOT NULL,     -- the site id, or the account hash
    first_at REAL NOT NULL,     -- since which check, without a break
    approved INTEGER NOT NULL DEFAULT 0,  -- the operator let it past the brake (agent/deletions.py)
    PRIMARY KEY (kind, subject)
);
CREATE INDEX IF NOT EXISTS lead_jobs_owner ON lead_jobs(owner_hash, created_at DESC, job_id DESC);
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

    def create_chat(self, chat_id: str, owner_hash: str, now: float, site: dict | None = None) -> None:
        """`site`: the live site this chat starts from (site_id, site_url, site_version, files, owner_edits)."""
        site = site or {}
        files = json.dumps([f.model_dump() for f in site["files"]]) if site else None
        edits = json.dumps(site["owner_edits"]) if site else None
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO chats (chat_id, owner_hash, created_at, updated_at, site_id, site_url, site_version, files, owner_edits)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (chat_id, owner_hash, now, now, site.get("site_id"), site.get("site_url"), site.get("site_version"), files, edits),
            )

    def site_chat(self, owner_hash: str, site_id: str) -> str | None:
        """The owner's most recently active chat for this site."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT chat_id FROM chats WHERE owner_hash = ? AND site_id = ? ORDER BY updated_at DESC, chat_id DESC LIMIT 1",
                (owner_hash, site_id),
            ).fetchone()
        return row["chat_id"] if row else None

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
                " json_extract(messages, '$[0].text') AS first_message, pending IS NOT NULL AS waiting"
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
        chat["pending"] = json.loads(chat["pending"]) if chat["pending"] else None
        chat["made_up"] = json.loads(chat["made_up"]) if chat["made_up"] else []
        chat["owner_edits"] = json.loads(chat["owner_edits"]) if chat["owner_edits"] else None
        return chat

    def add_message(self, chat_id: str, role: str, text: str, now: float, extra: dict | None = None) -> None:
        """Append a message; `extra` adds fields such as questions, made_up or suggestions."""
        with closing(self._connect()) as conn, conn:
            row = conn.execute("SELECT messages FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
            if row is None:
                return
            messages = json.loads(row["messages"]) + [{**(extra or {}), "role": role, "text": text, "at": now}]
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
        owner_edits: dict | None = None,
    ) -> None:
        """Record a publish (site_id, version, files, and what the owner changed by hand) or a rename (url only)."""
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
        if owner_edits is not None:
            sets.append("owner_edits = ?")
            args.append(json.dumps(owner_edits))
        with closing(self._connect()) as conn, conn:
            conn.execute(f"UPDATE chats SET {', '.join(sets)} WHERE chat_id = ?", (*args, chat_id))

    def set_pending(self, chat_id: str, pending: dict | None) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "UPDATE chats SET pending = ? WHERE chat_id = ?",
                (json.dumps(pending) if pending is not None else None, chat_id),
            )

    def take_pending(self, chat_id: str) -> dict | None:
        """The chat's pending questions, cleared in the same transaction: only one caller gets them."""
        with closing(self._connect()) as conn:
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT pending FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
                if row is None or row["pending"] is None:
                    conn.execute("COMMIT")
                    return None
                conn.execute("UPDATE chats SET pending = NULL WHERE chat_id = ?", (chat_id,))
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        return json.loads(row["pending"])

    def set_made_up(self, chat_id: str, made_up: list[dict]) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("UPDATE chats SET made_up = ? WHERE chat_id = ?", (json.dumps(made_up), chat_id))

    def delete_chats_before(self, cutoff: float) -> int:
        """Delete chats without a site not updated since `cutoff` (retention), with their drafts. A chat with a site
        goes only with its site or its account (agent/deletions.py)."""
        return self._delete_chats("site_id IS NULL AND updated_at < ?", [(cutoff,)])

    def chat_keys(self) -> list[dict]:
        """Every chat's id, owner and site."""
        with closing(self._connect()) as conn:
            return [dict(r) for r in conn.execute("SELECT chat_id, owner_hash, site_id FROM chats ORDER BY chat_id")]

    def delete_chats(self, chat_ids: list[str]) -> int:
        return self._delete_chats("chat_id = ?", [(c,) for c in chat_ids])

    def mark_deleted(self, site_ids: list[str], owner_hashes: set[str], now: float) -> dict[tuple[str, str], dict]:
        """Keep since when AgenTack has called these sites and accounts deleted (agent/deletions.py), and forget all it
        doesn't call so now. Returns deletion_marks()."""
        reported = [*(("site", s) for s in site_ids), *(("account", o) for o in sorted(owner_hashes))]
        with closing(self._connect()) as conn, conn:
            old = {(r["kind"], r["subject"]) for r in conn.execute("SELECT kind, subject FROM deletion_marks")}
            conn.executemany("DELETE FROM deletion_marks WHERE kind = ? AND subject = ?", sorted(old - set(reported)))
            conn.executemany("INSERT OR IGNORE INTO deletion_marks (kind, subject, first_at) VALUES (?, ?, ?)", [(*r, now) for r in reported])
        return self.deletion_marks()

    def deletion_marks(self) -> dict[tuple[str, str], dict]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT kind, subject, first_at, approved FROM deletion_marks ORDER BY first_at, kind, subject").fetchall()
        return {(r["kind"], r["subject"]): {"first_at": r["first_at"], "approved": bool(r["approved"])} for r in rows}

    def approve_deletions(self, first_before: float) -> int:
        with closing(self._connect()) as conn, conn:
            return conn.execute("UPDATE deletion_marks SET approved = 1 WHERE first_at <= ?", (first_before,)).rowcount

    def _delete_chats(self, where: str, each: list[tuple]) -> int:
        with closing(self._connect()) as conn, conn:
            count = sum(conn.execute(f"DELETE FROM chats WHERE {where}", args).rowcount for args in each)
            conn.execute("DELETE FROM drafts WHERE chat_id NOT IN (SELECT chat_id FROM chats)")
            return count

    # ---- drafts ---------------------------------------------------------------------------

    def set_draft(self, chat_id: str, round_: int, files: list[SiteFile], now: float) -> None:
        """The chat's draft is now this round's files (replacing an older round's)."""
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO drafts (chat_id, round, files, created_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (chat_id) DO UPDATE SET round = excluded.round, files = excluded.files,"
                " created_at = excluded.created_at",
                (chat_id, round_, json.dumps([f.model_dump() for f in files]), now),
            )

    def draft_round(self, chat_id: str) -> int | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT round FROM drafts WHERE chat_id = ?", (chat_id,)).fetchone()
        return int(row["round"]) if row else None

    def draft_file(self, chat_id: str, round_: int, path: str) -> SiteFile | None:
        """One file of the chat's draft, if the draft is still that round."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT value FROM drafts, json_each(drafts.files)"
                " WHERE chat_id = ? AND round = ? AND json_extract(value, '$.path') = ?",
                (chat_id, round_, path),
            ).fetchone()
        return SiteFile(**json.loads(row["value"])) if row else None

    def delete_draft(self, chat_id: str) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM drafts WHERE chat_id = ?", (chat_id,))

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


    # ---- AI credits: settlements AgenTack has not accepted yet (agent/credits.py) ---------------

    def save_settlement(self, request_id: str, outcome: str, cost_micros: int | None, reserved_at: float, now: float) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT OR IGNORE INTO credit_settlements (request_id, outcome, cost_micros, reserved_at, next_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (request_id, outcome, cost_micros, reserved_at, now),
            )

    def due_settlements(self, now: float, limit: int = 50) -> list[dict]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM credit_settlements WHERE next_at <= ? ORDER BY next_at LIMIT ?", (now, limit)
            ).fetchall()
        return [dict(r) for r in rows]

    def retry_settlement_at(self, request_id: str, next_at: float) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "UPDATE credit_settlements SET attempts = attempts + 1, next_at = ? WHERE request_id = ?",
                (next_at, request_id),
            )

    def delete_settlement(self, request_id: str) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM credit_settlements WHERE request_id = ?", (request_id,))

    def pending_settlements(self) -> int:
        with closing(self._connect()) as conn:
            return conn.execute("SELECT COUNT(*) FROM credit_settlements").fetchone()[0]

    # ---- ledger: what each build's model calls used (numbers only, kept) -------------------

    def add_usage(self, build_id: str, owner_hash: str, kind: str, outcome: str, totals: dict, now: float) -> None:
        rows = [
            (build_id, model, now, owner_hash, kind, outcome, c["calls"], c["input"], c["output"], c["cache_read"],
             c["cache_write"], prices.cost_micros(model, c))
            for model, c in totals.items()
        ]
        with closing(self._connect()) as conn, conn:
            conn.executemany("INSERT INTO ledger VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)

    def usage_totals(self, since: float, owner_hash: str | None = None, limit: int = 100) -> tuple[list, list]:
        """(totals per kind, totals per account and kind) since `since`; the second holds the `limit`
        accounts that cost the most. `owner_hash` narrows both to one account."""
        where, args = "at >= ?", [since]
        if owner_hash is not None:
            where, args = where + " AND owner_hash = ?", [since, owner_hash]
        sums = (
            "COUNT(DISTINCT build_id) AS builds, SUM(calls) AS calls, SUM(input) AS input, SUM(output) AS output,"
            " SUM(cache_read) AS cache_read, SUM(cache_write) AS cache_write,"
            " COALESCE(SUM(cost_micros), 0) AS cost_micros,"
            " COUNT(DISTINCT CASE WHEN cost_micros IS NULL THEN build_id END) AS unpriced_builds"
        )
        top = (
            f"SELECT owner_hash FROM ledger WHERE {where} GROUP BY owner_hash"
            " ORDER BY COALESCE(SUM(cost_micros), 0) DESC, owner_hash LIMIT ?"
        )
        with closing(self._connect()) as conn:
            kinds = conn.execute(f"SELECT kind, {sums} FROM ledger WHERE {where} GROUP BY kind", args).fetchall()
            accounts = conn.execute(
                f"SELECT owner_hash, kind, {sums} FROM ledger WHERE {where} AND owner_hash IN ({top})"
                " GROUP BY owner_hash, kind",
                (*args, *args, limit),
            ).fetchall()
        return [dict(r) for r in kinds], [dict(r) for r in accounts]

    # ---- lead jobs ------------------------------------------------------------------------

    def create_lead_job(self, job_id: str, owner_hash: str, now: float) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO lead_jobs (job_id, owner_hash, status, created_at) VALUES (?, ?, 'queued', ?)",
                (job_id, owner_hash, now),
            )

    def set_lead_stage(self, job_id: str, stage: str, info: dict | None = None) -> None:
        """A queued or running job is now at `stage` (and `info`, if given). A finished job is left alone."""
        sets, args = ["status = 'running'", "stage = ?"], [stage]
        if info is not None:
            sets.append("info = ?")
            args.append(json.dumps(info))
        with closing(self._connect()) as conn, conn:
            conn.execute(
                f"UPDATE lead_jobs SET {', '.join(sets)} WHERE job_id = ? AND status IN ('queued', 'running')",
                (*args, job_id),
            )

    def finish_lead_job(
        self, job_id: str, *, now: float, info: dict, csv: bytes | None = None, error: str | None = None
    ) -> bool:
        """Done (with its gzip CSV) or failed (with a code). False if it was no longer running (deleted)."""
        status = "failed" if error else "done"
        with closing(self._connect()) as conn, conn:
            return conn.execute(
                "UPDATE lead_jobs SET status = ?, stage = NULL, error = ?, finished_at = ?, info = ?, csv = ?"
                " WHERE job_id = ? AND status IN ('queued', 'running')",
                (status, error, now, json.dumps(info), csv, job_id),
            ).rowcount == 1

    def get_lead_job(self, job_id: str) -> dict | None:
        """The job without its CSV (`has_csv` says whether there is one)."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT job_id, owner_hash, status, stage, error, created_at, finished_at, info, csv IS NOT NULL AS has_csv"
                " FROM lead_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
        return _lead_job(row) if row else None

    def list_lead_jobs(self, owner_hash: str, limit: int) -> list[dict]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT job_id, owner_hash, status, stage, error, created_at, finished_at, info, csv IS NOT NULL AS has_csv"
                " FROM lead_jobs WHERE owner_hash = ? ORDER BY created_at DESC, job_id DESC LIMIT ?",
                (owner_hash, limit),
            ).fetchall()
        return [_lead_job(r) for r in rows]

    def lead_csv(self, job_id: str) -> bytes | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT csv FROM lead_jobs WHERE job_id = ?", (job_id,)).fetchone()
        return bytes(row["csv"]) if row and row["csv"] is not None else None

    def delete_lead_job(self, job_id: str) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM lead_jobs WHERE job_id = ?", (job_id,))

    def delete_lead_jobs_before(self, cutoff: float) -> int:
        """Retention: jobs that finished before `cutoff`, with their CSVs."""
        with closing(self._connect()) as conn, conn:
            return conn.execute(
                "DELETE FROM lead_jobs WHERE finished_at IS NOT NULL AND finished_at < ?", (cutoff,)
            ).rowcount

    def fail_unfinished_lead_jobs(self, now: float) -> int:
        """At startup: jobs left queued or running by a process that stopped are failed (shutdown)."""
        with closing(self._connect()) as conn, conn:
            return conn.execute(
                "UPDATE lead_jobs SET status = 'failed', stage = NULL, error = 'shutdown', finished_at = ?"
                " WHERE status IN ('queued', 'running')",
                (now,),
            ).rowcount


def _lead_job(row) -> dict:
    job = dict(row)
    job["info"] = json.loads(job["info"] or "{}")
    job["has_csv"] = bool(job["has_csv"])
    return job


# ---- schema versions ---------------------------------------------------------------------------

SCHEMA_VERSION = 7


def read_site_chats(path: Path) -> list[dict]:
    """Id, site, address and last activity of every chat with a site, the longest unused first. Nothing they say. The
    database is opened read-only (a Store writes to it when it opens it)."""
    with closing(sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True, timeout=10)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(
            "SELECT chat_id, site_id, site_url, updated_at FROM chats WHERE site_id IS NOT NULL ORDER BY updated_at, chat_id")]


def _migrate(conn: sqlite3.Connection) -> None:
    """Bring an older database up to SCHEMA_VERSION. Runs before _SCHEMA, in one transaction.

    0 -> 1: chats moved from "owned by a key" (key_hash) to "owned by an account" (owner_hash).
    A key hash can't be turned into an account hash without the key itself, and the only chats
    so far are operators' test chats from the internal-only service, so they are deleted, along
    with the per-key build counters (new_site, follow_up). IP and LLM-call counters stay valid.

    1 -> 2: chats gain `pending` and `made_up` (empty for existing chats); the drafts table is
    created by _SCHEMA. Nothing is deleted.

    2 -> 3: the lead_jobs table, created by _SCHEMA. Nothing else changes.

    3 -> 4: the ledger table, created by _SCHEMA. Nothing else changes.

    4 -> 5: the credit_settlements table, created by _SCHEMA. Nothing else changes.

    5 -> 6: chats gain `owner_edits` (empty for existing chats). Nothing is deleted.

    6 -> 7: the deletion_marks table, created by _SCHEMA. Nothing else changes.
    """
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    columns = {row[1] for row in conn.execute("PRAGMA table_info(chats)")}
    if not columns:
        return  # a new database: _SCHEMA creates everything
    if version < 1 and "key_hash" in columns:
        with conn:
            chats = conn.execute("DELETE FROM chats").rowcount
            conn.execute("DELETE FROM usage WHERE kind IN ('new_site', 'follow_up')")
            conn.execute("ALTER TABLE chats RENAME COLUMN key_hash TO owner_hash")
            conn.execute("PRAGMA user_version = 1")
        log.info("store.migrated version=1 chats_deleted=%d", chats)
    if "pending" not in columns:
        with conn:
            conn.execute("ALTER TABLE chats ADD COLUMN pending TEXT")
            conn.execute("ALTER TABLE chats ADD COLUMN made_up TEXT")
            conn.execute("PRAGMA user_version = 2")
        log.info("store.migrated version=2")
    if version < 3:
        log.info("store.migrated version=3")
    if version < 4:
        log.info("store.migrated version=4")
    if version < 5:
        log.info("store.migrated version=5")
    if "owner_edits" not in columns:
        with conn:
            conn.execute("ALTER TABLE chats ADD COLUMN owner_edits TEXT")
        log.info("store.migrated version=6")
    if version < 7:
        log.info("store.migrated version=7")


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
