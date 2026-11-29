"""Reference data the checks look things up in. All synthetic, stored as CSVs in backend/data.

- tax_registry.csv: what the tax authority holds for each tax ID (legal name, status, state).
- sanctions.csv: a small watch list (names are invented).
- vendor_master.csv: vendors the company already pays. Approved runs are added to the same table,
  so duplicate and shared-bank-account checks see every vendor onboarded so far.
"""

import csv
import functools
import re
from pathlib import Path

from app import ids, names

DATA = Path(__file__).resolve().parent.parent / "data"


def _read(name: str) -> list[dict]:
    with open(DATA / name, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


@functools.cache
def tax_registry() -> dict[str, dict]:
    return {_tax_key(row["tax_id"]): row for row in _read("tax_registry.csv")}


@functools.cache
def sanctions() -> list[dict]:
    return _read("sanctions.csv")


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


def add_vendor(conn, vendor_id: str, legal_name: str, country: str, tax_id: str, key: str, run_id: str, at: str):
    conn.execute(
        "INSERT INTO vendors (id, legal_name, country, tax_id, bank_key, status, onboarded_at, run_id) "
        "VALUES (?, ?, ?, ?, ?, 'active', ?, ?)",
        (vendor_id, legal_name, country, _tax_key(tax_id), key, at, run_id),
    )
