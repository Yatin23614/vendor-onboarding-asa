"""Fixed answers for tests and the end-to-end run (VO_VERIFIERS=fake). No network."""

from .base import Verdict

NAMES = {
    ("vies", "DE100000001"): "Beispiel Handels GmbH",
    ("companies_house", "00000006"): "Example Trading Limited",
    ("gleif", "5493001KJTIIGC8Y1R12"): "Example Holdings plc",
    ("ifsc", "HDFC0CAGSBK"): "HDFC Bank – Example Branch",
}


def verdict(service: str, key: str) -> Verdict:
    if key.startswith("NF") or key.endswith("000"):
        return Verdict(service, key, "not_found")
    if "DOWN" in key:
        return Verdict(service, key, "unknown", detail={"reason": "fake: service down"})
    return Verdict(service, key, "confirmed", name=NAMES.get((service, key)), status="active")
