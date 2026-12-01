"""GLEIF (Legal Entity Identifier records)."""

import httpx

from . import base
from .base import Verdict

URL = "https://api.gleif.org/api/v1/lei-records/{key}"


def fetch(key: str, client: httpx.Client) -> Verdict:
    response = client.get(URL.format(key=key), headers={"Accept": "application/vnd.api+json"})
    if response.status_code == 404:
        return Verdict("gleif", key, "not_found")
    base.check_status(response)
    if response.status_code != 200:
        return base.unknown("gleif", key, f"HTTP {response.status_code}")
    body = base.get_json(response)
    attributes = body["data"]["attributes"]
    name = attributes["entity"]["legalName"]["name"]
    if not isinstance(name, str) or not name.strip():
        return base.unknown("gleif", key, "no legal name in the answer")
    return Verdict("gleif", key, "confirmed", name=name, status=attributes["registration"]["status"])
