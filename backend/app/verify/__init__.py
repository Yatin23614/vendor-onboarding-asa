"""Free official checks on business identifiers: EU VIES (German VAT IDs), Companies House (UK company
numbers), GLEIF (the optional LEI) and the IFSC directory (Indian bank branches). Which apply to a vendor is in
app/countries.py.

`lookup()` checks the cache, calls the service and stores the answer unless it is `unknown`.
VO_VERIFIERS is off | live | fake. Empty or unset means "choose": off when VO_LLM=off, fake in demo mode
(VO_DEMO_USERS=1), otherwise live. Runs of the built-in samples never call outside services in any mode
(see pipeline.is_sample_run).
"""

import datetime
import os

from .. import db
from . import base, companies_house, fake, gleif, ifsc, vies
from .base import Verdict

CACHE_HOURS = 24
SERVICES = {"vies": vies, "companies_house": companies_house, "gleif": gleif, "ifsc": ifsc}
_last: dict[str, dict] = {}  # the latest outcome per service in this process, unknown included


def mode() -> str:
    value = os.environ.get("VO_VERIFIERS", "").strip().lower()
    if value in ("off", "live", "fake"):
        return value
    if os.environ.get("VO_LLM", "").strip().lower() == "off":
        return "off"
    return "fake" if os.environ.get("VO_DEMO_USERS", "").strip() == "1" else "live"


def _remember(verdict: Verdict) -> None:
    _last[verdict.service] = {"outcome": verdict.outcome, "at": verdict.checked_at or db.now()}


def _cached(c, service: str, key: str) -> Verdict | None:
    row = c.execute("SELECT * FROM verifications WHERE service = ? AND key = ?", (service, key)).fetchone()
    if not row:
        return None
    try:
        age = datetime.datetime.fromisoformat(db.now()) - datetime.datetime.fromisoformat(row["checked_at"])
    except ValueError:
        return None
    if age >= datetime.timedelta(hours=CACHE_HOURS):
        return None
    return Verdict(service, key, row["outcome"], row["name"], row["status"], db.loads(row["detail"]) or {},
                   row["checked_at"])


def _store(c, v: Verdict) -> None:
    c.execute(
        "INSERT INTO verifications (service, key, outcome, name, status, detail, checked_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (service, key) DO UPDATE SET outcome = excluded.outcome, name = excluded.name, "
        "status = excluded.status, detail = excluded.detail, checked_at = excluded.checked_at",
        (v.service, v.key, v.outcome, v.name, v.status, db.dumps(v.detail), v.checked_at))


def lookup(service: str, key: str, *, conn=None) -> Verdict:
    if service not in SERVICES:
        raise ValueError(f"unknown verifier: {service}")
    key = (key or "").strip().upper().replace(" ", "")
    current = mode()
    if current == "off":
        return base.unknown(service, key, "verifiers are off")
    if current == "fake":
        v = fake.verdict(service, key)
        v.checked_at = db.now()
        _remember(v)
        return v
    if not base.KEY_FORMS[service].fullmatch(key):
        return base.unknown(service, key, "not a well-formed identifier, so nothing was sent")
    c = conn or db.conn()
    hit = _cached(c, service, key)
    if hit:
        return hit
    if not base.SLOTS.acquire(timeout=base.SLOT_WAIT):  # a slow service must not stall the run
        return base.unknown(service, key, "busy")
    try:
        client = base.new_client()
        try:
            v = base.call_with_retry(SERVICES[service].fetch, service, key, client)
        finally:
            client.close()
    finally:
        base.SLOTS.release()
    v.checked_at = db.now()
    _remember(v)
    if v.outcome != "unknown":
        _store(c, v)
    return v


def last_outcomes() -> dict[str, dict]:
    """For each service: its latest outcome and when. This process's calls first, else the newest stored row."""
    out = {}
    for service in SERVICES:
        if service in _last:
            out[service] = {"outcome": _last[service]["outcome"], "at": _last[service]["at"]}
            continue
        row = db.conn().execute("SELECT outcome, checked_at FROM verifications WHERE service = ? "
                                "ORDER BY checked_at DESC LIMIT 1", (service,)).fetchone()
        out[service] = {"outcome": row["outcome"], "at": row["checked_at"]} if row else {"outcome": None, "at": None}
    return out
