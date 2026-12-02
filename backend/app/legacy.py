"""Rows stored before the app became India-only (ADR-0009).

New submissions are India-only, but runs stored earlier may be for a UK, German or US vendor. Their decisions
must still be re-checkable against the lists they saw (pipeline.recheck): the tax-registry rule says "valid
format, not in the registry" (review) or "not valid, not looked up" (skipped), so it needs to know whether such
an old tax ID was well formed. That is all this module does; nothing new is ever checked with it.
"""

import re

from app.ids import _clean

_EIN_BAD_PREFIXES = {"00", "07", "08", "09", "17", "18", "19", "28", "29", "49", "69", "70", "78", "79", "89", "96", "97"}


def _ein_ok(value: str) -> bool:
    return bool(re.fullmatch(r"[0-9]{9}", value)) and value[:2] not in _EIN_BAD_PREFIXES


def _gb_vat_ok(value: str) -> bool:
    digits = value[2:]
    if not value.startswith("GB") or not re.fullmatch(r"[0-9]{9}", digits):
        return False
    total = sum(int(d) * w for d, w in zip(digits[:7], range(8, 1, -1))) + int(digits[7:])
    return total % 97 == 0 or (total + 55) % 97 == 0


def _de_vat_ok(value: str) -> bool:
    digits = value[2:]
    if not value.startswith("DE") or not re.fullmatch(r"[1-9][0-9]{8}", digits):
        return False
    product = 10
    for d in digits[:8]:
        product = (2 * ((int(d) + product) % 10 or 10)) % 11
    check = 11 - product
    return (0 if check == 10 else check) == int(digits[8])


_RULES = {"US": _ein_ok, "GB": _gb_vat_ok, "DE": _de_vat_ok}


def tax_id_well_formed(tax_id: str | None, country: str | None) -> bool:
    """Whether an old run's tax ID for a UK, German or US vendor had a valid format and check digit."""
    rule = _RULES.get(country or "")
    return bool(rule and rule(_clean(tax_id)))
