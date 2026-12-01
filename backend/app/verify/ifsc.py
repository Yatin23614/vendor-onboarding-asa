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
                   detail={"city": body.get("CITY"), "state": body.get("STATE")})
