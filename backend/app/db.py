"""SQLite storage. One file, created on first use; JSON columns hold the nested parts."""

import datetime
import json
import os
import sqlite3
import threading
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
VAR = Path(os.environ.get("VO_VAR_DIR", BACKEND / "var"))

SCHEMA = """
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
    submission TEXT NOT NULL,
    result TEXT,
    risk_chance REAL,
    risk_band TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    at TEXT NOT NULL,
    stage TEXT NOT NULL,
    state TEXT NOT NULL,               -- started | done
    summary TEXT,
    data TEXT
);
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    declared_type TEXT NOT NULL,
    filename TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    path TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vendors (
    id TEXT PRIMARY KEY,
    legal_name TEXT NOT NULL,
    country TEXT NOT NULL,
    tax_id TEXT NOT NULL,
    bank_key TEXT NOT NULL,
    status TEXT NOT NULL,
    onboarded_at TEXT NOT NULL,
    run_id TEXT
);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    at TEXT NOT NULL,
    to_addr TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    at TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT
);
CREATE TABLE IF NOT EXISTS shadow_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    model TEXT NOT NULL,
    key TEXT NOT NULL,
    live TEXT NOT NULL,
    shadow TEXT NOT NULL,
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_run ON events(run_id, id);
CREATE INDEX IF NOT EXISTS audit_run ON audit(run_id, id);
"""

_local = threading.local()
_init_lock = threading.Lock()
_initialised: set[str] = set()


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")


def db_path() -> Path:
    return VAR / "vendor_onboarding.db"


def conn() -> sqlite3.Connection:
    path = str(db_path())
    cached = getattr(_local, "conns", {})
    if path not in cached:
        db_path().parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(path, timeout=10, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        with _init_lock:
            if path not in _initialised:
                c.executescript(SCHEMA)
                existing = {r[1] for r in c.execute("PRAGMA table_info(runs)")}
                for column, kind in (("risk_chance", "REAL"), ("risk_band", "TEXT")):
                    if column not in existing:  # databases made before the risk score
                        c.execute(f"ALTER TABLE runs ADD COLUMN {column} {kind}")
                _initialised.add(path)
                from app.registry import seed_vendor_master
                seed_vendor_master(c)
        cached[path] = c
        _local.conns = cached
    return cached[path]


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def loads(text: str | None):
    return json.loads(text) if text else None


def audit(run_id: str | None, action: str, actor: str = "system", **detail) -> None:
    conn().execute(
        "INSERT INTO audit (run_id, at, actor, action, detail) VALUES (?, ?, ?, ?, ?)",
        (run_id, now(), actor, action, dumps(detail)),
    )


def reset_for_tests(path: Path) -> None:
    global VAR
    VAR = path
    _local.conns = {}
