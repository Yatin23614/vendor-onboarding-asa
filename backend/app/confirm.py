"""The confirmation gate for local readings (ADR-0002).

A document read by a local reader (the label reader, or OCR then the label reader) is used only if
independent evidence backs up every value the checks will look at. Check digits, agreement with the
vendor's form, a clear document title, a readable image. Anything unconfirmed goes to the LLM.

The rule this protects: a local reader may skip a decision (escalate), but never cause a negative
one. So every reading that would make a check fail, or need a review, is escalated too. Local
readings that agree with the form are the only ones used, and a check can only fail on them if the
document and the form agree with each other, which the LLM would read the same way.
"""

import datetime

from app import ids, names

# What each document type must show before a local reading can stand in for the LLM's.
REQUIRED = {
    "tax_certificate": ["tax_id", "legal_name"],
    "incorporation_certificate": ["legal_name"],
    "bank_letter": ["account_holder", "letter_date"],
    "insurance_certificate": ["insured_name", "expiry_date"],
}
# Bank fields the checks compare with the form. If the form has one, the reading must have it too,
# otherwise the bank-detail comparison would cover less than the LLM's reading would.
BANK_KEYS = {
    "iban": ids.validate_iban,
    "account_number": None,
    "ifsc": ids.validate_ifsc,
    "routing_number": ids.validate_routing,
    "sort_code": ids.validate_sort_code,
}
OCR_MIN_CONFIDENCE = 0.75
BANK_LETTER_MAX_AGE_DAYS = 365


def _get(data: dict, path: str):
    value = data
    for part in path.split("."):
        value = (value or {}).get(part) if isinstance(value, dict) else None
    return value.strip() if isinstance(value, str) else value


def _date(value) -> datetime.date | None:
    try:
        return datetime.date.fromisoformat(value) if value else None
    except ValueError:
        return None


class _Gate:
    def __init__(self):
        self.confirmed: list[str] = []
        self.problems: list[str] = []

    def need(self, ok: bool, confirmed: str, problem: str):
        (self.confirmed if ok else self.problems).append(confirmed if ok else problem)


def _same_name(read, expected) -> bool:
    return bool(read and expected) and names.compare(read, expected) == "same"


def confirm(doc_type: str, reading: dict, sub: dict, image: dict | None, today: datetime.date,
            unreadable_limit: float) -> dict:
    """{ok, confirmed_by, escalated_because}. `reading` is a local extraction result."""
    g = _Gate()
    fields = reading.get("fields") or {}

    if not reading.get("readable") or not fields:
        g.problems.append("nothing could be read locally")
        return {"ok": False, "confirmed_by": [], "escalated_because": g.problems}

    detected = reading.get("detected_type")
    g.need(detected == doc_type, "the title says what the document is",
           f"the title doesn't clearly say it is a {doc_type.replace('_', ' ')}"
           + (f" (it looks like: {detected.replace('_', ' ')})" if detected not in (None, "other", "unknown") else ""))

    if image is not None:
        chance = image.get("unreadable_chance")
        g.need(chance is not None and chance < unreadable_limit, "the scan is clear",
               "the scan may be hard to read")
        confidence = reading.get("ocr_confidence")
        g.need(confidence is not None and confidence >= OCR_MIN_CONFIDENCE,
               f"OCR is {confidence or 0:.0%} sure", f"OCR is only {confidence or 0:.0%} sure")

    missing = [f for f in REQUIRED.get(doc_type, []) if not fields.get(f)]
    g.need(not missing, "every required field is there",
           "missing: " + ", ".join(m.replace("_", " ") for m in missing))

    legal = _get(sub, "company.legal_name")
    country = _get(sub, "company.country")

    if doc_type == "tax_certificate":
        tax_id = fields.get("tax_id")
        if tax_id:
            valid = country in ids.TAX_VALIDATORS and ids.validate_tax_id(tax_id, country)[1] is None
            g.need(valid, "tax ID check digit", "the tax ID read has no valid check digit")
            form = _get(sub, "tax.tax_id")
            g.need(bool(form) and ids._clean(form) == ids._clean(tax_id), "tax ID equals the form",
                   "the tax ID read differs from the form")
        if fields.get("legal_name"):
            g.need(_same_name(fields["legal_name"], legal), "name equals the form",
                   "the name read isn't exactly the form's")
        status = (fields.get("registration_status") or "").lower()
        if status:
            g.need("active" in status and "inactive" not in status, "status is active",
                   f"status reads '{fields['registration_status']}'")

    elif doc_type == "incorporation_certificate":
        if fields.get("legal_name"):
            g.need(_same_name(fields["legal_name"], legal), "name equals the form",
                   "the name read isn't exactly the form's")
        form_number = _get(sub, "company.registration_number")
        if form_number and fields.get("registration_number"):
            g.need(ids._clean(form_number) == ids._clean(fields["registration_number"]),
                   "registration number equals the form", "the registration number differs from the form")

    elif doc_type == "bank_letter":
        holder = fields.get("account_holder")
        if holder:
            g.need(_same_name(holder, _get(sub, "bank.account_holder")), "account holder equals the form",
                   "the account holder read isn't exactly the form's")
        for key, validator in BANK_KEYS.items():
            form_value, read_value = _get(sub, f"bank.{key}"), fields.get(key)
            label = key.replace("_", " ")
            if form_value and not read_value:
                g.problems.append(f"{label} not found on the letter")
            elif read_value:
                if validator is not None:
                    g.need(validator(read_value)[1] is None, f"{label} check digits",
                           f"the {label} read fails its check")
                g.need(bool(form_value) and ids._clean(form_value) == ids._clean(read_value),
                       f"{label} equals the form", f"the {label} read differs from the form")
        letter = _date(fields.get("letter_date"))
        if fields.get("letter_date"):
            g.need(letter is not None and 0 <= (today - letter).days <= BANK_LETTER_MAX_AGE_DAYS,
                   "letter is recent", "the letter date read would make it too old")

    elif doc_type == "insurance_certificate":
        if fields.get("insured_name"):
            g.need(_same_name(fields["insured_name"], legal), "insured name equals the form",
                   "the insured name read isn't exactly the form's")
        expiry = _date(fields.get("expiry_date"))
        if fields.get("expiry_date"):
            g.need(expiry is not None and (expiry - today).days > 30, "policy is valid",
                   "the expiry date read would make it expired or nearly so")

    return {"ok": not g.problems, "confirmed_by": g.confirmed, "escalated_because": g.problems}
