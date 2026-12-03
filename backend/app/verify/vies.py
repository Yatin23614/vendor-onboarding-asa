"""EU VIES (VAT number check). The test service is the same call on `check-vat-test-service`."""

import httpx

from . import base
from .base import Verdict

URL = "https://ec.europa.eu/taxation_customs/vies/rest-api/check-vat-number"
TEMPORARY = {"MS_UNAVAILABLE", "MS_MAX_CONCURRENT_REQ", "SERVICE_UNAVAILABLE", "TIMEOUT", "GLOBAL_MAX_CONCURRENT_REQ"}


def fetch(key: str, client: httpx.Client) -> Verdict:
    response = client.post(URL, json={"countryCode": key[:2], "vatNumber": key[2:]})
    body = base.get_json(response)
    if not isinstance(body, dict):
        base.check_status(response)
        return base.unknown("vies", key, f"HTTP {response.status_code}, not JSON")
    # A member state that is down answers 200 or 500 with an error body: that is "don't know", not "no".
    errors = body.get("errorWrappers") or []
    codes = [str(e.get("error")) for e in errors if isinstance(e, dict)]
    if body.get("userError") and body["userError"] not in ("VALID", "INVALID"):
        codes.append(str(body["userError"]))
    if codes or body.get("actionSucceed") is False:
        return base.unknown("vies", key, "VIES: " + (", ".join(codes) or "action failed"))
    if not isinstance(body.get("valid"), bool):
        base.check_status(response)
        return base.unknown("vies", key, "VIES gave no verdict")
    if not body["valid"]:
        return Verdict("vies", key, "not_found")
    name = (body.get("name") or "").strip()
    return Verdict("vies", key, "confirmed", name=None if name in ("", "---") else name)
