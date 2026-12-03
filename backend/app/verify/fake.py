"""Fixed answers for tests and the end-to-end run (VO_VERIFIERS=fake). No network."""

from .base import Verdict

NAMES = {
    ("vies", "DE100000001"): "Beispiel Handels GmbH",
    ("companies_house", "00000006"): "Example Trading Limited",
    ("gleif", "5493001KJTIIGC8Y1R12"): "Example Holdings plc",
    ("ifsc", "HDFC0CAGSBK"): "HDFC Bank – Example Branch",
}

# The made-up banks of the sample data, by the first four letters of their IFSC (scripts/make_samples.py), so a
# demo in fake mode fills the bank name. Any other code is confirmed without a bank name.
SAMPLE_BANKS = {
    "SFHB": "Saffron Harbour Bank", "DKHB": "Deccan Highland Bank", "WGCB": "Western Ghats Co-operative Bank",
    "ASCB": "Arabian Sea Commercial Bank", "IPMB": "Indraprastha Merchant Bank", "PCKT": "Peacock Trust Bank",
    "SBRM": "Sabarmati Rural Bank", "TMCB": "Tamarind Coast Bank", "MCBK": "Marina Coast Bank",
    "BNYG": "Banyan Grove Bank",
}


def verdict(service: str, key: str) -> Verdict:
    if key.startswith("NF") or key.endswith("000"):
        return Verdict(service, key, "not_found")
    if "DOWN" in key:
        return Verdict(service, key, "unknown", detail={"reason": "fake: service down"})
    name = NAMES.get((service, key))
    if service == "ifsc" and not name and key[:4] in SAMPLE_BANKS:
        name = f"{SAMPLE_BANKS[key[:4]]} – Example Branch"
    detail = {}
    if service == "ifsc" and name:
        bank, _, branch = name.partition(" – ")
        detail = {"bank": bank, "branch": branch, "city": "Mumbai", "state": "Maharashtra"}
    return Verdict(service, key, "confirmed", name=name, status="active", detail=detail)
