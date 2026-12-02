"""IFSC directory (a branch code, never an account number)."""

import httpx

from . import base
from .base import Verdict

URL = "https://ifsc.razorpay.com/{key}"


def fetch(key: str, client: httpx.Client) -> Verdict:
    response = client.get(URL.format(key=key))
    if response.status_code == 404:
        return Verdict("ifsc", key, "not_found")
    base.check_status(response)
    if response.status_code != 200:
        return base.unknown("ifsc", key, f"HTTP {response.status_code}")
    body = base.get_json(response)
    bank, branch = body["BANK"], body["BRANCH"]
    if not isinstance(bank, str) or not isinstance(branch, str):
        return base.unknown("ifsc", key, "unexpected answer")
    return Verdict("ifsc", key, "confirmed", name=f"{bank} – {branch}",
                   detail={"bank": bank, "branch": branch, "city": body.get("CITY"), "state": body.get("STATE")})


def bank_and_branch(verdict: Verdict) -> tuple[str | None, str | None]:
    """The bank and branch of a confirmed IFSC verdict. Rows cached before the detail held them are read from the
    name ("BANK – BRANCH")."""
    detail = verdict.detail or {}
    bank, branch = detail.get("bank"), detail.get("branch")
    if not bank and verdict.name:
        bank, _, branch = verdict.name.partition(" – ")
    return (bank or "").strip() or None, (branch or "").strip() or None
