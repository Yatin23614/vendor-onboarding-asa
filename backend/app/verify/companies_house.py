"""Companies House. The network proxy adds the API key: this code sends no auth header and reads no key."""

import httpx

from . import base
from .base import Verdict

URL = "https://api.company-information.service.gov.uk/company/{key}"


def fetch(key: str, client: httpx.Client) -> Verdict:
    response = client.get(URL.format(key=key))
    code = response.status_code
    if code == 404:
        return Verdict("companies_house", key, "not_found")
    base.check_status(response)
    if code != 200:  # 400, 401, 403 (a missing or wrong key) and anything else: we just don't know
        return base.unknown("companies_house", key, f"HTTP {code}")
    body = base.get_json(response)
    if not isinstance(body, dict) or not body.get("company_name"):
        return base.unknown("companies_house", key, "unexpected answer")
    return Verdict("companies_house", key, "confirmed", name=body["company_name"], status=body.get("company_status"))
