"""The system of record (ADR-0003): runs, checks, vendors, outbox, events, audit, registry snapshots.

SQLite by default (one file, nothing to install: right for a demo). Set VO_DB_URL=postgresql://...
for Postgres (several reviewers at once, LISTEN/NOTIFY for the live view). Both are reached through
the same `conn().execute(sql, params)` with SQLite-style SQL; the Postgres connection translates
the few differences (`?` placeholders, json_extract, autoincrement ids).

The audit trail is append-only in both: triggers refuse UPDATE and DELETE, and each row carries the
hash of the one before, so editing history breaks a chain that verify_audit() checks.

File bytes (uploads, ELA pictures, registry snapshots) are not here: see files.py.
"""

import contextlib
import csv
import datetime
import hashlib
import json
import os
import re
import sqlite3
import threading
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
VAR = Path(os.environ.get("VO_VAR_DIR", BACKEND / "var"))

TABLES = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,              -- running | approved | pending | rejected | error
    pending_kind TEXT,                 -- vendor_action | internal_review
    vendor_name TEXT,
    country TEXT,
    source TEXT,                       -- sample name, 'form' or 'resubmission'
    parent_id TEXT,
    superseded_by TEXT,
    attempt INTEGER NOT NULL DEFAULT 1,
    submission {json} NOT NULL,
    result {json},
    risk_chance {real},
    risk_band TEXT,
    owner_user_id INTEGER              -- the vendor account that submitted it through the portal, else NULL
);
CREATE TABLE IF NOT EXISTS events (
    id {serial},
    run_id TEXT NOT NULL,
    at TEXT NOT NULL,
    stage TEXT NOT NULL,               -- a stage id, 'complete' or 'error'
    state TEXT NOT NULL,               -- started | done
    summary TEXT,
    data {json}
);
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    declared_type TEXT NOT NULL,
    filename TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    path TEXT NOT NULL                 -- key in the file store (files.py)
);
CREATE TABLE IF NOT EXISTS document_fingerprints (
    document_id TEXT PRIMARY KEY,      -- documents.id (ADR-0012: reuse across applicants)
    run_id TEXT NOT NULL,              -- the run that first sent it
    sha256 TEXT NOT NULL,
    text_hash TEXT,                    -- sha256 of the normalised text layer, for PDFs with one
    image_hash TEXT,                   -- 256-bit difference hash of page 1, for scans (no text layer)
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vendors (
    id TEXT PRIMARY KEY,
    legal_name TEXT NOT NULL,
    country TEXT NOT NULL,
    tax_id TEXT NOT NULL,
    bank_key TEXT NOT NULL,
    status TEXT NOT NULL,
    onboarded_at TEXT NOT NULL,
    run_id TEXT,
    bank TEXT                          -- JSON of the bank fields in use (NULL: read them from the approved run)
);
CREATE TABLE IF NOT EXISTS outbox (
    id {serial},
    run_id TEXT NOT NULL,
    at TEXT NOT NULL,
    to_addr TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
    id {serial},
    run_id TEXT,
    at TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    detail {json},
    prev_hash TEXT,
    hash TEXT
);
CREATE TABLE IF NOT EXISTS shadow_runs (
    id {serial},
    model TEXT NOT NULL,
    key TEXT NOT NULL,
    live TEXT NOT NULL,
    shadow TEXT NOT NULL,
    at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS llm_calls (
    id {serial},
    at TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    method TEXT NOT NULL,              -- llm_text | llm_vision
    outcome TEXT NOT NULL,             -- ok | rate_limited | server_error | client_error | timeout | network | bad_answer | unusable
    attempts INTEGER NOT NULL,
    duration_ms INTEGER NOT NULL,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    document_sha256 TEXT NOT NULL,     -- for purpose 'pet': the answer's cache key
    purpose TEXT NOT NULL DEFAULT 'extract'  -- extract (reading a document) | pet (Pip's answers)
);
CREATE TABLE IF NOT EXISTS extraction_cache (
    key TEXT PRIMARY KEY,              -- <document sha256>:<model>:p<prompt version>
    value {json} NOT NULL,             -- the LLM's reading, as extract._ask_llm returns it
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS verifications (
    service TEXT NOT NULL,             -- vies | companies_house | gleif | ifsc
    key TEXT NOT NULL,                 -- the business identifier we asked about (nothing else is sent or kept)
    outcome TEXT NOT NULL,             -- confirmed | not_found (unknown is never stored)
    name TEXT,
    status TEXT,
    detail TEXT,
    checked_at TEXT NOT NULL,
    PRIMARY KEY (service, key)
);
CREATE TABLE IF NOT EXISTS drafts (
    user_id INTEGER PRIMARY KEY,       -- one half-filled company form per vendor account
    data TEXT NOT NULL,                -- form values as JSON, at most 32 KB, never files
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bank_changes (
    id TEXT PRIMARY KEY,               -- BC-XXXXXXXX
    vendor_id TEXT NOT NULL,
    owner_user_id INTEGER NOT NULL,    -- the vendor account that asked
    bank TEXT NOT NULL,                -- JSON of the new bank fields
    document_key TEXT,                 -- the bank letter in the file store
    checks TEXT NOT NULL,              -- JSON list of check rows (checks.check_bank_change)
    status TEXT NOT NULL,              -- blocked | needs_vendor | awaiting_first | awaiting_second | applied | rejected
    first_by INTEGER,
    first_at TEXT,
    called_vendor INTEGER,
    second_by INTEGER,
    second_at TEXT,
    rejected_by INTEGER,
    note TEXT,                         -- the first approver's note
    reject_note TEXT,                  -- why it was stopped (staff only, never shown to the vendor)
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS bank_changes_owner ON bank_changes(owner_user_id, created_at);
CREATE INDEX IF NOT EXISTS bank_changes_status ON bank_changes(status, created_at);
-- At most one open request per vendor record, held by the database itself (two requests sent at once).
CREATE UNIQUE INDEX IF NOT EXISTS bank_changes_one_open ON bank_changes(vendor_id)
    WHERE status IN ('needs_vendor', 'awaiting_first', 'awaiting_second');
CREATE TABLE IF NOT EXISTS reminders (
    vendor_id TEXT NOT NULL,
    kind TEXT NOT NULL,                -- insurance | bank_letter
    threshold INTEGER NOT NULL,        -- days before the due date: 30, 7 or 0
    due_on TEXT NOT NULL,              -- the date the document expires (ISO)
    queued_at TEXT NOT NULL,
    PRIMARY KEY (vendor_id, kind, threshold, due_on)  -- one email per vendor, document, threshold and expiry date
);
CREATE TABLE IF NOT EXISTS registry_snapshots (
    id TEXT PRIMARY KEY,               -- sha256 of the list's bytes
    source TEXT NOT NULL,              -- tax_registry | sanctions
    file_key TEXT NOT NULL,
    rows INTEGER NOT NULL,
    first_seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    id {serial},
    email TEXT UNIQUE NOT NULL,        -- lower case, see auth.normalise_email
    name TEXT NOT NULL,
    role TEXT NOT NULL,                -- viewer | reviewer | admin | vendor
    password_hash TEXT NOT NULL,       -- scrypt$N$r$p$salt$hash, see auth.hash_password
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    password_changed_at TEXT NOT NULL, -- failed sign-ins before this moment no longer count (auth._locked)
    must_change_password INTEGER NOT NULL DEFAULT 0,  -- 1: an admin set the password, so only /account until it is changed
    company_name TEXT                  -- vendors only (self sign-up)
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,               -- sha256 of the cookie token (the token itself is never stored)
    user_id INTEGER NOT NULL,
    csrf TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    ip TEXT,
    user_agent TEXT
);
CREATE TABLE IF NOT EXISTS login_events (
    id {serial},
    email TEXT NOT NULL,
    user_id INTEGER,
    at TEXT NOT NULL,
    ok INTEGER NOT NULL,               -- 0 failed | 1 signed in | 2 unlocked by auth.unlock (with an ip, it also lifts that address block)
    ip TEXT,
    user_agent TEXT
);
CREATE TABLE IF NOT EXISTS signup_attempts (
    ip TEXT,                           -- request.client.host, every attempt counts (auth.signup)
    at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS password_resets (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS password_resets_user ON password_resets(user_id);
CREATE TABLE IF NOT EXISTS password_reset_limits (
    bucket TEXT PRIMARY KEY,
    attempts INTEGER NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS signups_made (
    ip TEXT,                           -- one row per account a vendor made (auth.signup), for its own limit
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS signup_attempts_ip ON signup_attempts(ip, at);
CREATE INDEX IF NOT EXISTS signups_made_ip ON signups_made(ip, at);
CREATE INDEX IF NOT EXISTS login_events_email ON login_events(email, id);
CREATE INDEX IF NOT EXISTS login_events_ip ON login_events(ip, at);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS events_run ON events(run_id, id);
CREATE INDEX IF NOT EXISTS audit_run ON audit(run_id, id);
CREATE INDEX IF NOT EXISTS vendors_tax ON vendors(tax_id);
CREATE INDEX IF NOT EXISTS fingerprints_text ON document_fingerprints(text_hash);
CREATE INDEX IF NOT EXISTS documents_sha ON documents(sha256);
CREATE INDEX IF NOT EXISTS vendors_bank ON vendors(bank_key);
CREATE INDEX IF NOT EXISTS runs_created ON runs(created_at);
CREATE INDEX IF NOT EXISTS llm_calls_at ON llm_calls(at);
"""

SQLITE_TYPES = {"json": "TEXT", "real": "REAL", "serial": "INTEGER PRIMARY KEY AUTOINCREMENT"}
PG_TYPES = {"json": "JSONB", "real": "DOUBLE PRECISION", "serial": "BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY"}

SQLITE_GUARDS = """
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
BEGIN SELECT RAISE(ABORT, 'the audit trail is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT, 'the audit trail is append-only'); END;
"""
PG_GUARDS = [
    """CREATE OR REPLACE FUNCTION audit_append_only() RETURNS trigger LANGUAGE plpgsql AS
       $$ BEGIN RAISE EXCEPTION 'the audit trail is append-only'; END $$""",
    "DROP TRIGGER IF EXISTS audit_append_only ON audit",
    """CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON audit
       FOR EACH STATEMENT EXECUTE FUNCTION audit_append_only()""",
    "CREATE EXTENSION IF NOT EXISTS pg_trgm",
    "CREATE INDEX IF NOT EXISTS vendors_name_trgm ON vendors USING gin (legal_name gin_trgm_ops)",
]

_local = threading.local()
_init_lock = threading.Lock()
_initialised: set[str] = set()


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")


def url() -> str | None:
    value = os.environ.get("VO_DB_URL", "").strip()
    return value if value.startswith(("postgres://", "postgresql://")) else None


def dialect() -> str:
    return "postgres" if url() else "sqlite"


def db_path() -> Path:
    return VAR / "vendor_onboarding.db"


# ---------------------------------------------------------------- Postgres adapter

_JSON_EXTRACT = re.compile(r"json_extract\((\w+),\s*'\$\.([\w.]+)'\)")
_AVG_JSON = re.compile(r"AVG\(json_extract\((\w+),\s*'\$\.([\w.]+)'\)\)")


def to_postgres(sql: str) -> str:
    """SQLite-style SQL as this app writes it, in Postgres's dialect."""
    sql = _AVG_JSON.sub(lambda m: f"AVG(({m[1]} #>> '{{{m[2].replace('.', ',')}}}')::numeric)", sql)
    sql = _JSON_EXTRACT.sub(lambda m: f"({m[1]} #>> '{{{m[2].replace('.', ',')}}}')", sql)
    return sql.replace("%", "%%").replace("?", "%s")


class Row(dict):
    """A dict that also answers row[0], like sqlite3.Row."""

    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


class PgConnection:
    def __init__(self, dsn: str):
        import psycopg
        from psycopg.types.string import TextLoader

        self.raw = psycopg.connect(dsn, autocommit=True)
        # JSON columns come back as text, exactly as from SQLite; the app parses them itself.
        for name in ("json", "jsonb"):
            self.raw.adapters.register_loader(name, TextLoader)
        self.raw.row_factory = lambda cursor: (
            (lambda values: Row(zip([c.name for c in cursor.description], values))) if cursor.description else None)

    def execute(self, sql: str, params=()):
        return self.raw.execute(to_postgres(sql), tuple(params))


# ---------------------------------------------------------------- connections

def conn():
    key = url() or str(db_path())
    cached = getattr(_local, "conns", {})
    if key not in cached:
        c = _connect_postgres(key) if url() else _connect_sqlite(key)
        cached[key] = c
        _local.conns = cached
    return cached[key]


def _connect_sqlite(path: str):
    db_path().parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(path, timeout=10, isolation_level=None)
    c.row_factory = sqlite3.Row
    with _init_lock:
        if path not in _initialised:
            # Once per file (WAL mode is stored in it). Switching it on every new connection failed with
            # "database is locked", without waiting, whenever another thread was writing at that moment.
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(TABLES.format(**SQLITE_TYPES))
            _add_missing_columns(c, {r[1] for r in c.execute("PRAGMA table_info(runs)")},
                                 {r[1] for r in c.execute("PRAGMA table_info(audit)")}, "REAL")
            _add_missing_user_columns(c, {r[1] for r in c.execute("PRAGMA table_info(users)")})
            _add_missing_owner_column(c, {r[1] for r in c.execute("PRAGMA table_info(runs)")})
            _add_missing_purpose_column(c, {r[1] for r in c.execute("PRAGMA table_info(llm_calls)")})
            _add_missing_vendor_bank_column(c, {r[1] for r in c.execute("PRAGMA table_info(vendors)")})
            _add_missing_reject_note_column(c, {r[1] for r in c.execute("PRAGMA table_info(bank_changes)")})
            _widen_reminders_key(c, {r[1] for r in c.execute("PRAGMA table_info(reminders)") if r[5]})
            c.executescript(SQLITE_GUARDS)
            _initialised.add(path)
            _seed_vendor_master(c)
    return c


def _connect_postgres(dsn: str):
    c = PgConnection(dsn)
    with _init_lock:
        if dsn not in _initialised and os.environ.get("VO_DB_MIGRATE", "1") == "0":
            _initialised.add(dsn)  # production: the schema is made by scripts.migrate as the owner role
        if dsn not in _initialised:
            c.raw.execute("SELECT pg_advisory_lock(7701)")  # one process creates the schema at a time
            try:
                for statement in TABLES.format(**PG_TYPES).split(";"):
                    if statement.strip():
                        c.raw.execute(statement)
                _add_missing_user_columns(c, {r["column_name"] for r in c.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = 'users'").fetchall()})
                _add_missing_owner_column(c, {r["column_name"] for r in c.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = 'runs'").fetchall()})
                _add_missing_purpose_column(c, {r["column_name"] for r in c.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = 'llm_calls'").fetchall()})
                _add_missing_vendor_bank_column(c, {r["column_name"] for r in c.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = 'vendors'").fetchall()})
                _add_missing_reject_note_column(c, {r["column_name"] for r in c.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = 'bank_changes'").fetchall()})
                _widen_reminders_key(c, {r["column_name"] for r in c.execute(
                    "SELECT k.column_name FROM information_schema.table_constraints t "
                    "JOIN information_schema.key_column_usage k ON k.constraint_name = t.constraint_name "
                    "AND k.table_schema = t.table_schema WHERE t.table_schema = current_schema() "
                    "AND t.table_name = 'reminders' AND t.constraint_type = 'PRIMARY KEY'").fetchall()})
                for statement in PG_GUARDS:
                    c.raw.execute(statement)
                _seed_vendor_master(c)
            finally:
                c.raw.execute("SELECT pg_advisory_unlock(7701)")
            _initialised.add(dsn)
    return c


def _seed_vendor_master(c) -> None:
    """A new database starts with the vendors the company already pays (data/vendor_master.csv).
    Part of making the database, like the tables, so it lives here rather than in registry.py,
    which reads from the database and so must not be needed to create it."""
    from app.ids import tax_key  # a leaf module: format rules only, no imports of its own

    if c.execute("SELECT COUNT(*) FROM vendors").fetchone()[0]:
        return
    with open(BACKEND / "data" / "vendor_master.csv", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            c.execute(
                "INSERT INTO vendors (id, legal_name, country, tax_id, bank_key, status, onboarded_at, run_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                (row["vendor_id"], row["legal_name"], row["country"], tax_key(row["tax_id"]), row["bank_key"],
                 row["status"], row["onboarded_at"]),
            )


def _add_missing_columns(c, runs_columns: set, audit_columns: set, real: str):
    """Databases made by earlier versions of the app."""
    for column, kind in (("risk_chance", real), ("risk_band", "TEXT")):
        if column not in runs_columns:
            c.execute(f"ALTER TABLE runs ADD COLUMN {column} {kind}")
    for column in ("prev_hash", "hash"):
        if column not in audit_columns:
            c.execute(f"ALTER TABLE audit ADD COLUMN {column} TEXT")


USER_COLUMNS = (("must_change_password", "INTEGER NOT NULL DEFAULT 0"), ("company_name", "TEXT"))


def _add_missing_user_columns(c, columns: set) -> None:
    """Users tables made before a column existed (both stores; scripts.migrate runs this too)."""
    for column, kind in USER_COLUMNS:
        if column not in columns:
            c.execute(f"ALTER TABLE users ADD COLUMN {column} {kind}")


def _add_missing_purpose_column(c, columns: set) -> None:
    """llm_calls tables made before Pip (both stores; scripts.migrate runs this too)."""
    if "purpose" not in columns:
        c.execute("ALTER TABLE llm_calls ADD COLUMN purpose TEXT NOT NULL DEFAULT 'extract'")


def _add_missing_vendor_bank_column(c, columns: set) -> None:
    """Vendors tables made before bank-detail changes (both stores; scripts.migrate runs this too). Old rows keep
    NULL: their bank is read from the approved run's submission when needed (bank_changes.vendor_bank)."""
    if "bank" not in columns:
        c.execute("ALTER TABLE vendors ADD COLUMN bank TEXT")


WIDE_KEY = ("vendor_id", "kind", "threshold", "due_on")


def _widen_reminders_key(c, key_columns: set) -> None:
    """Reminders made before `due_on` was part of the key (both stores): once a document was renewed and its date
    moved a year on, the old 30/7/0 rows would have silenced the next cycle. The rows are only bookkeeping, but
    losing them would send every email again, so the change is one transaction that keeps them.

    Postgres: the key is replaced in place (the table keeps its rows, owner and grants; a rebuild would drop the
    app role's grants). SQLite: the table is rebuilt under BEGIN IMMEDIATE, so a crash or a second process can't
    leave it half done. Both look again inside the transaction, so two processes starting together do it once."""
    if not key_columns or "due_on" in key_columns:
        return
    if isinstance(c, PgConnection):
        with c.raw.transaction():
            c.raw.execute("LOCK TABLE reminders IN ACCESS EXCLUSIVE MODE")
            found = c.raw.execute(
                "SELECT con.conname, array_agg(att.attname::text) AS columns FROM pg_constraint con "
                "JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = ANY (con.conkey) "
                "WHERE con.conrelid = to_regclass('reminders') AND con.contype = 'p' GROUP BY con.conname").fetchone()
            if found is not None and "due_on" in found["columns"]:
                return
            if found is not None:
                c.raw.execute(f'ALTER TABLE reminders DROP CONSTRAINT "{found["conname"]}"')
            c.raw.execute(f"ALTER TABLE reminders ADD PRIMARY KEY ({', '.join(WIDE_KEY)})")
        return
    c.execute("BEGIN IMMEDIATE")
    try:
        if "due_on" not in {r[1] for r in c.execute("PRAGMA table_info(reminders)") if r[5]}:
            c.execute("DROP TABLE IF EXISTS reminders_new")  # left over from a rebuild that never finished
            c.execute("CREATE TABLE reminders_new (vendor_id TEXT NOT NULL, kind TEXT NOT NULL, "
                      "threshold INTEGER NOT NULL, due_on TEXT NOT NULL, queued_at TEXT NOT NULL, "
                      f"PRIMARY KEY ({', '.join(WIDE_KEY)}))")
            c.execute("INSERT INTO reminders_new SELECT vendor_id, kind, threshold, due_on, queued_at FROM reminders")
            c.execute("DROP TABLE reminders")
            c.execute("ALTER TABLE reminders_new RENAME TO reminders")
    except BaseException:
        c.execute("ROLLBACK")
        raise
    c.execute("COMMIT")


def _add_missing_reject_note_column(c, columns: set) -> None:
    """bank_changes tables made before the reject note had its own column (both stores)."""
    if "reject_note" not in columns:
        c.execute("ALTER TABLE bank_changes ADD COLUMN reject_note TEXT")


def _add_missing_owner_column(c, columns: set) -> None:
    """Runs tables made before the vendor portal (both stores; scripts.migrate runs this too)."""
    if "owner_user_id" not in columns:
        c.execute("ALTER TABLE runs ADD COLUMN owner_user_id INTEGER")
    c.execute("CREATE INDEX IF NOT EXISTS runs_owner ON runs (owner_user_id)")  # the portal lists by owner


@contextlib.contextmanager
def transaction():
    """All statements inside commit together or not at all."""
    c = conn()
    if isinstance(c, PgConnection):
        with c.raw.transaction():
            yield c
        return
    if c.in_transaction:  # already inside one: join it
        yield c
        return
    c.execute("BEGIN IMMEDIATE")
    try:
        yield c
    except BaseException:
        c.execute("ROLLBACK")
        raise
    c.execute("COMMIT")


def notify(channel: str, payload: str) -> None:
    """Postgres only: wake listeners (the live run view). SQLite listeners poll instead."""
    c = conn()
    if isinstance(c, PgConnection):
        c.raw.execute("SELECT pg_notify(%s, %s)", (channel, payload))


class Listener:
    """Waits for a run's next event. Postgres: LISTEN on a channel, woken by NOTIFY the moment an event
    is written. SQLite: there is no push, so it simply waits a short poll interval."""

    POLL = 0.15

    def __init__(self, channel: str):
        self.channel = channel
        self.raw = None
        if url():
            import psycopg

            self.raw = psycopg.connect(url(), autocommit=True)
            self.raw.execute(f"LISTEN {channel}")

    def wait(self, key: str, timeout: float = 5.0) -> None:
        if self.raw is None:
            import time

            time.sleep(self.POLL)
            return
        for note in self.raw.notifies(timeout=timeout):
            if note.payload == key:
                return

    def close(self) -> None:
        if self.raw is not None:
            self.raw.close()


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def loads(text: str | None):
    return json.loads(text) if text else None


# ---------------------------------------------------------------- audit trail

def _audit_hash(prev_hash: str | None, run_id, at, actor, action, detail: str) -> str:
    body = json.dumps([prev_hash, run_id, at, actor, action, detail], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def audit(run_id: str | None, action: str, actor: str = "system", **detail) -> None:
    """Append one line to the audit trail, chained to the line before it."""
    detail_text = dumps(detail)
    # Writers are serialised by the database itself: SQLite's single write lock (BEGIN IMMEDIATE), and an
    # advisory lock in Postgres. A Python lock here could deadlock against a transaction in another thread.
    with transaction() as c:
        if isinstance(c, PgConnection):
            c.raw.execute("SELECT pg_advisory_xact_lock(7702)")  # one writer extends the chain at a time
        last = c.execute("SELECT hash FROM audit ORDER BY id DESC LIMIT 1").fetchone()
        prev_hash = last[0] if last else None
        at = now()
        c.execute("INSERT INTO audit (run_id, at, actor, action, detail, prev_hash, hash) VALUES (?, ?, ?, ?, ?, ?, ?)",
                  (run_id, at, actor, action, detail_text, prev_hash,
                   _audit_hash(prev_hash, run_id, at, actor, action, _canonical(detail_text))))


def verify_audit() -> dict:
    """{ok, rows, broken_at}: recompute every hash; any edited, removed or reordered line breaks it."""
    rows = conn().execute("SELECT id, run_id, at, actor, action, detail, prev_hash, hash FROM audit ORDER BY id").fetchall()
    prev = None
    for r in rows:
        if r["hash"] is None and prev is None:  # lines written before the chain existed
            continue
        if r["prev_hash"] != prev or r["hash"] != _audit_hash(prev, r["run_id"], r["at"], r["actor"], r["action"],
                                                               _canonical(r["detail"])):
            return {"ok": False, "rows": len(rows), "broken_at": r["id"]}
        prev = r["hash"]
    return {"ok": True, "rows": len(rows), "broken_at": None}


def _canonical(detail: str | None) -> str | None:
    """One spelling of the same JSON. Postgres JSONB re-orders keys and spacing, so the hash covers the
    content, not the text."""
    if not detail:
        return detail
    return json.dumps(json.loads(detail), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


# ---------------------------------------------------------------- tests

def reset_for_tests(path: Path) -> None:
    """A fresh, empty store: a new SQLite file under `path`, or a wiped Postgres schema."""
    global VAR
    VAR = path
    _local.conns = {}
    if url():
        import psycopg

        with psycopg.connect(url(), autocommit=True) as raw:
            raw.execute("DROP SCHEMA public CASCADE")
            raw.execute("CREATE SCHEMA public")
        _initialised.discard(url())
