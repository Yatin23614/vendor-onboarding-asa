"""Reference data the checks look things up in. All synthetic, stored as CSVs in backend/data.

- tax_registry.csv: what the tax authority holds for each tax ID (legal name, status, state).
- sanctions.csv: a small watch list (names are invented).
- vendor_master.csv: vendors the company already pays. Approved runs are added to the same table,
  so duplicate and shared-bank-account checks see every vendor onboarded so far.

Registry snapshots (ADR-0003): the tax registry and sanctions list change over time, and "not on the
sanctions list" only means something together with *which* list. Every run records the snapshot it
was checked against (sha256 of the list's bytes, kept in the file store), so any old decision can be
re-checked against exactly the lists it saw, or against today's.
"""

import contextlib
import contextvars
import csv
import io
import re
from pathlib import Path

from app import ids, names

DATA = Path(__file__).resolve().parent.parent / "data"
LISTS = {"tax_registry": "tax_registry.csv", "sanctions": "sanctions.csv"}

_as_of: contextvars.ContextVar[dict | None] = contextvars.ContextVar("registry_as_of", default=None)
_parsed: dict[str, list[dict]] = {}       # snapshot id -> rows
_current: dict[tuple, tuple[float, str]] = {}  # (source, store) -> (file mtime, snapshot id)


def _read(name: str) -> list[dict]:
    with open(DATA / name, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _parse(data: bytes) -> list[dict]:
    return list(csv.DictReader(io.StringIO(data.decode("utf-8"))))


def _snapshot_id(source: str) -> str:
    """The current file's snapshot, stored in the file store and recorded the first time it is seen."""
    from app import db, files

    path = DATA / LISTS[source]
    mtime = path.stat().st_mtime
    where = (source, str(DATA), str(db.VAR), db.url())  # a new database or file store needs it recorded again
    hit = _current.get(where)
    if hit and hit[0] == mtime:
        return hit[1]
    data = path.read_bytes()
    snapshot = files.sha256(data)
    key = files.put(data, f"registry/{source}", "csv")
    rows = _parse(data)
    _parsed[snapshot] = rows
    db.conn().execute("INSERT INTO registry_snapshots (id, source, file_key, rows, first_seen) VALUES (?, ?, ?, ?, ?) "
                      "ON CONFLICT (id) DO NOTHING", (snapshot, source, key, len(rows), db.now()))
    _current[where] = (mtime, snapshot)
    return snapshot


def current_snapshots() -> dict[str, str]:
    return {source: _snapshot_id(source) for source in LISTS}


def _rows(source: str) -> list[dict]:
    pinned = (_as_of.get() or {}).get(source)
    snapshot = pinned or _snapshot_id(source)
    if snapshot not in _parsed:
        from app import files

        data = files.get(f"registry/{source}/{snapshot}.csv")
        if data is None:
            raise LookupError(f"{source} snapshot {snapshot} is not in the file store")
        _parsed[snapshot] = _parse(data)
    return _parsed[snapshot]


@contextlib.contextmanager
def as_of(snapshots: dict[str, str] | None):
    """Look things up in the lists a past run saw. None means today's lists."""
    token = _as_of.set(snapshots)
    try:
        yield
    finally:
        _as_of.reset(token)


def tax_registry() -> dict[str, dict]:
    return {_tax_key(row["tax_id"]): row for row in _rows("tax_registry")}


def sanctions() -> list[dict]:
    return _rows("sanctions")


def _tax_key(tax_id: str | None) -> str:
    return re.sub(r"[\s\-./]", "", tax_id or "").upper()


def lookup_tax_id(tax_id: str | None) -> dict | None:
    return tax_registry().get(_tax_key(tax_id))


def screen_sanctions(name: str | None) -> tuple[str, dict] | None:
    """('match' | 'possible', entry) for the closest watch-list name, or None."""
    best, best_score = None, 0.0
    for entry in sanctions():
        verdict = names.compare(name, entry["name"])
        score = names.similarity(name, entry["name"])
        if verdict == "same":
            return "match", entry
        if score > best_score:
            best, best_score = entry, score
    if best is not None and best_score >= 0.85:
        return "possible", best
    return None


def bank_key(bank: dict, country: str | None) -> str | None:
    """One string per real bank account, whatever way it was written down."""
    iban = ids.validate_iban(bank.get("iban"))[0] if bank.get("iban") else ""
    if iban:
        return f"IBAN:{iban}"
    account = re.sub(r"\D", "", bank.get("account_number") or "")
    if not account:
        return None
    if bank.get("ifsc"):
        return f"IFSC:{ids.validate_ifsc(bank['ifsc'])[0]}:{account}"
    if bank.get("routing_number"):
        return f"ABA:{re.sub(r'\D', '', bank['routing_number'])}:{account}"
    if bank.get("sort_code"):
        return f"SORT:{re.sub(r'\D', '', bank['sort_code'])}:{account}"
    return f"ACCT:{country}:{account}"


def seed_vendor_master(conn) -> None:
    if conn.execute("SELECT COUNT(*) FROM vendors").fetchone()[0]:
        return
    for row in _read("vendor_master.csv"):
        conn.execute(
            "INSERT INTO vendors (id, legal_name, country, tax_id, bank_key, status, onboarded_at, run_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
            (row["vendor_id"], row["legal_name"], row["country"], _tax_key(row["tax_id"]), row["bank_key"],
             row["status"], row["onboarded_at"]),
        )


def vendors_with_tax_id(conn, tax_id: str | None) -> list[dict]:
    rows = conn.execute("SELECT * FROM vendors WHERE tax_id = ?", (_tax_key(tax_id),)).fetchall()
    return [dict(r) for r in rows]


def vendors_with_bank(conn, key: str | None) -> list[dict]:
    if not key:
        return []
    return [dict(r) for r in conn.execute("SELECT * FROM vendors WHERE bank_key = ?", (key,)).fetchall()]


def vendors_named(conn, legal_name: str | None) -> list[dict]:
    rows = conn.execute("SELECT * FROM vendors").fetchall()
    return [dict(r) for r in rows if names.compare(legal_name, r["legal_name"]) == "same"]


def vendors_similar(conn, legal_name: str | None, limit: int = 5) -> list[dict]:
    """Existing vendors with a similar name, best first: Postgres uses its trigram index (pg_trgm),
    SQLite compares every row in Python. For "is this a renamed existing vendor?" searches."""
    from app import db

    if not legal_name:
        return []
    if db.dialect() == "postgres":
        rows = conn.execute("SELECT *, similarity(legal_name, ?) AS score FROM vendors WHERE legal_name % ? "
                            "ORDER BY score DESC LIMIT ?", (legal_name, legal_name, limit)).fetchall()
        return [dict(r) for r in rows]
    scored = [(names.similarity(legal_name, r["legal_name"]), dict(r)) for r in conn.execute("SELECT * FROM vendors")]
    return [dict(r, score=round(sc, 3)) for sc, r in sorted(scored, key=lambda x: -x[0])[:limit] if sc >= 0.6]


def add_vendor(conn, vendor_id: str, legal_name: str, country: str, tax_id: str, key: str, run_id: str, at: str):
    conn.execute(
        "INSERT INTO vendors (id, legal_name, country, tax_id, bank_key, status, onboarded_at, run_id) "
        "VALUES (?, ?, ?, ?, ?, 'active', ?, ?)",
        (vendor_id, legal_name, country, _tax_key(tax_id), key, at, run_id),
    )
