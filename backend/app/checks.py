"""The rules engine. Every check adds one row:

    result    passed | failed | review | warning | skipped
    severity  blocker  (a hard stop: the vendor is rejected)
              fixable  (the vendor can fix it: pending, we ask them)
              review   (a person must look: pending, procurement reviewer)
              info     (shown, never changes the decision)
    reason    what the procurement team reads
    request   what we ask the vendor for (fixable only)

The LLM never adds rows. It only turned documents into fields, which these rules then test.
"""

import datetime
import os
import re
from dataclasses import dataclass, field

from app import countries, ids, names, registry
from app.schema import COUNTRY_NAMES, DOC_LABELS, tidy_phone

FREE_MAIL = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "rediffmail.com", "icloud.com", "proton.me"}
BANK_LETTER_MAX_AGE_DAYS = 365
NEW_COMPANY_DAYS = 180
HIGH_SPEND_USD = 100_000
INSURANCE_SPEND_USD = 250_000
INSURANCE_CATEGORIES = {"logistics", "facilities"}
OCR_MIN_CONFIDENCE = 0.75

FIELD_LABELS = {
    "company.legal_name": "Legal company name",
    "company.entity_type": "Type of business (company, LLP, partnership, sole proprietor)",
    "company.country": "Country of registration",
    "company.address.line1": "Registered address",
    "company.address.city": "City",
    "company.address.postal_code": "Postal code",
    "tax.tax_id": "Tax ID",
    "tax.pan": "PAN",
    "bank.account_holder": "Bank account holder name",
    "bank.account_number": "Bank account number",
    "bank.ifsc": "IFSC code",
    "bank.routing_number": "ABA routing number",
    "bank.sort_code": "Sort code",
    "bank.iban": "IBAN",
    "contact.name": "Contact person",
    "contact.email": "Contact email",
    "category": "What you will supply (category)",
}
TAX_LABEL = ids.TAX_LABEL  # India's; checks name each country's own (countries.tax_label)


def field_label(path: str, country: str | None) -> str:
    """A field's name as the vendor's form shows it: the tax ID is the country's own ("GSTIN", "EIN" ...)."""
    if path == "tax.tax_id":
        return countries.tax_label(country)
    return FIELD_LABELS.get(path, path)


def doc_label(country: str | None, doc_type: str) -> str:
    """A document's name in the vendor's country ("GST registration certificate", "Form W-9 or IRS EIN letter")."""
    return countries.doc_label(country, doc_type)
TAX_PROBLEMS = {
    "length": "has the wrong number of characters",
    "pattern": "is not in the right format",
    "state_code": "starts with a state code that doesn't exist",
    "pan_type": "contains a PAN that isn't valid",
    "checksum": "has a typing mistake (its check digit doesn't match)",
    "prefix": "doesn't start the way it should",
}


# A phone number's layout: an optional + at the start, then digits, each optionally after one space, dot or
# dash; one group of 1-5 digits may sit in brackets, e.g. "+44 (0)20 7946 0958". Each step takes exactly one
# digit (or one bracket group), so the pattern can't backtrack badly on long input.
PHONE_RE = re.compile(r"\+?(?:[0-9]|\([0-9]{1,5}\))(?:[ .\-]?(?:[0-9]|\([0-9]{1,5}\)))*")  # ASCII digits, as phone.js
PHONE_MIN_DIGITS, PHONE_MAX_DIGITS = 7, 15  # 15: the longest number E.164 allows
PHONE_HINT = "7 to 15 digits; spaces, dashes, dots, one pair of brackets and a + at the start are fine"


def phone_ok(value) -> bool:
    """A light check, not a numbering plan: 7 to 15 digits in the layout PHONE_RE allows (a + only at the start,
    at most one pair of brackets, no doubled separators; repeated spaces count as one, see tidy_phone), and not one digit repeated (0000000)."""
    text = tidy_phone(value or "") if isinstance(value, str) else ""
    if not PHONE_RE.fullmatch(text) or text.count("(") > 1:
        return False
    digits = [ch for ch in text if ch in "0123456789"]
    return PHONE_MIN_DIGITS <= len(digits) <= PHONE_MAX_DIGITS and len(set(digits)) > 1


def today() -> datetime.date:
    override = os.environ.get("VO_TODAY")
    return datetime.date.fromisoformat(override) if override else datetime.date.today()


def get(data: dict, path: str):
    value = data
    for part in path.split("."):
        value = (value or {}).get(part) if isinstance(value, dict) else None
    return value.strip() if isinstance(value, str) else value


def _date(value) -> datetime.date | None:
    try:
        return datetime.date.fromisoformat(value) if value else None
    except ValueError:
        return None


@dataclass
class Ctx:
    sub: dict
    docs: dict  # declared doc type -> {"id", "filename", "extraction"}
    conn: object
    today: datetime.date = field(default_factory=today)

    @property
    def country(self) -> str | None:
        return get(self.sub, "company.country")

    @property
    def legal_name(self) -> str | None:
        return get(self.sub, "company.legal_name")

    def fields(self, doc_type: str) -> dict:
        doc = self.docs.get(doc_type)
        if not doc or doc["extraction"]["detected_type"] != doc_type:
            return {}
        return doc["extraction"]["fields"]


class Checks:
    def __init__(self, stage: str):
        self.stage = stage
        self.items: list[dict] = []

    def _add(self, check_id, title, result, severity, reason=None, request=None, group=None, **evidence):
        self.items.append({"id": check_id, "stage": self.stage, "title": title, "result": result,
                           "severity": severity, "reason": reason, "request": request, "group": group or check_id,
                           "evidence": evidence})

    def ok(self, check_id, title, reason=None, **evidence):
        self._add(check_id, title, "passed", "info", reason, **evidence)

    def fix(self, check_id, title, reason, request, group=None, **evidence):
        """Checks sharing a group ask the vendor for the same thing, so the request is sent once."""
        self._add(check_id, title, "failed", "fixable", reason, request, group, **evidence)

    def block(self, check_id, title, reason, **evidence):
        self._add(check_id, title, "failed", "blocker", reason, **evidence)

    def review(self, check_id, title, reason, **evidence):
        self._add(check_id, title, "review", "review", reason, **evidence)

    def warn(self, check_id, title, reason, **evidence):
        self._add(check_id, title, "warning", "info", reason, **evidence)

    def skip(self, check_id, title, reason):
        self._add(check_id, title, "skipped", "info", reason)


# ---------------------------------------------------------------- completeness

def required_fields(sub: dict) -> list[str]:
    """The fields every vendor fills, then the tax and bank fields of its country (app/countries.py). A run
    stored with no country is asked for one (new submissions always carry one: schema.Company)."""
    country = get(sub, "company.country")
    needed = ["company.legal_name", "company.entity_type", "company.country", "company.address.line1",
              "company.address.city", "company.address.postal_code", "tax.tax_id", "bank.account_holder"]
    for path in countries.required_paths(country, sub):
        if path not in needed:
            needed.append(path)
    return needed + ["contact.name", "contact.email", "category"]


def needs_insurance(sub: dict) -> bool:
    spend = get(sub, "annual_spend_usd") or 0
    return get(sub, "category") in INSURANCE_CATEGORIES or spend >= INSURANCE_SPEND_USD


def required_documents(sub: dict) -> list[str]:
    """The documents this vendor must attach, in the country's order: some always, some for its type of business
    (a German partnership is in the commercial register too), insurance for some categories or a large spend.
    A country we don't know follows India's list."""
    country = countries.get(get(sub, "company.country")) or countries.COUNTRIES[countries.DEFAULT]
    entity = get(sub, "company.entity_type")
    docs = []
    for d in country.documents:
        if (d.when == "always" or (d.when == "entity" and entity in d.entities)
                or (d.when == "insurance" and needs_insurance(sub))):
            docs.append(d.key)
    return docs


def insurance_reason(sub: dict) -> str:
    if get(sub, "category") in INSURANCE_CATEGORIES:
        return f"{get(sub, 'category')} vendors work on our sites or carry our goods"
    return f"expected spend is over ${INSURANCE_SPEND_USD:,}"


def _check_required(c: Checks, sub: dict, paths: list[str]):
    missing = [p for p in paths if not get(sub, p)]
    if missing:
        labels = [field_label(p, get(sub, "company.country")) for p in missing]
        c.fix("required_fields", "All required fields filled in",
              f"{len(missing)} required field(s) are empty: {', '.join(labels)}.",
              "Please fill in: " + ", ".join(labels) + ".", missing=missing)
    else:
        c.ok("required_fields", "All required fields filled in")


def check_completeness(ctx: Ctx) -> list[dict]:
    c = Checks("completeness")
    _check_required(c, ctx.sub, required_fields(ctx.sub))

    for doc_type in required_documents(ctx.sub):
        label = doc_label(ctx.country, doc_type)
        title = f"{label} attached"
        if doc_type in ctx.docs:
            c.ok(f"doc_present:{doc_type}", title, filename=ctx.docs[doc_type]["filename"])
        else:
            why = f" (needed because {insurance_reason(ctx.sub)})" if doc_type == "insurance_certificate" else ""
            c.fix(f"doc_present:{doc_type}", title, f"No {_lower(label)} was attached{why}.",
                  f"Please upload your {_lower(label)}{why}.")
    return c.items


def _lower(label: str) -> str:
    """A label inside a sentence: the first letter lower case, unless the first word is an abbreviation (GST, VAT)."""
    first = label.split(" ", 1)[0]
    return label if first.isupper() or first.startswith("Form") else label[0].lower() + label[1:]


# ---------------------------------------------------------------- documents

def check_documents(ctx: Ctx) -> list[dict]:
    c = Checks("documents")
    for doc_type, doc in ctx.docs.items():
        ext = doc["extraction"]
        label = doc_label(ctx.country, doc_type)
        if _too_poor_to_read(ext):
            # Nothing usable came out of a scan the quality model calls unreadable: what it "is" is a guess,
            # so the only fair ask is a clearer copy (added by _check_scan).
            _check_scan(c, doc_type, doc, ext, label)
            continue
        if not ext["readable"]:
            c.review(f"readable:{doc_type}", f"{label} could be read",
                     f"'{doc['filename']}' is a scan we could not read automatically. A reviewer must read it "
                     "and type in the details.")
            continue
        detected = ext["detected_type"]
        if detected != doc_type:
            what = (_a(doc_label(ctx.country, detected)) if detected in DOC_LABELS
                    else "an invoice" if detected == "invoice" else "a different document")
            c.fix(f"doc_type:{doc_type}", f"{label} is the right document",
                  f"'{doc['filename']}' was uploaded as {_a(label)} but is {what}.",
                  f"The file '{doc['filename']}' you sent as your {_lower(label)} looks like {what}. "
                  f"Please upload your {_lower(label)} instead.", detected=detected)
        else:
            c.ok(f"doc_type:{doc_type}", f"{label} is the right document", method=ext["method"])
        if ext.get("scan"):
            _check_scan(c, doc_type, doc, ext, label)
    _check_review_requests(c, ctx)
    return c.items


def _a(label: str) -> str:
    """"a bank letter", "an IRS ...", "a GST registration certificate"."""
    text = _lower(label)
    vowel = text[0].lower() in "aeiou" or text.split(" ", 1)[0] in ("IRS", "MCA")
    return ("an " if vowel else "a ") + text


def _check_review_requests(c: Checks, ctx: Ctx):
    """A document the vendor asked a person to look at (ADR-0008) goes to a reviewer: a review row, never a
    blocker, and never in place of any other check (they all ran above, on the file itself)."""
    for doc_type, request in sorted((ctx.sub.get("document_reviews") or {}).items()):
        if doc_type not in ctx.docs or not isinstance(request, dict) or request.get("review_requested") is not True:
            continue
        label = doc_label(ctx.country, doc_type)
        note = request.get("note")
        # The reason is our own words only. The vendor's note is free text, so it stays in `evidence.note`, which
        # the run page shows apart, labelled as the vendor's words, never as if the app had said it.
        c.review(f"vendor_asked_review:{doc_type}", f"{label}: vendor asked for a person to check it",
                 "The vendor asked for a person to look at this document when they sent it. "
                 + ("Their note is shown below, in their own words." if note else "They left no note."), note=note)


def _too_poor_to_read(ext: dict) -> bool:
    from app import scan

    chance = (ext.get("scan") or {}).get("unreadable_chance")
    return chance is not None and chance >= scan.unreadable_limit() and (not ext["readable"] or not ext["fields"])


def _check_scan(c: Checks, doc_type: str, doc: dict, ext: dict, label: str | None = None):
    """The learned image checks. They can ask for a clearer copy or for a person; never pass or fail a vendor."""
    from app import scan

    label = label or DOC_LABELS.get(doc_type, doc_type)
    image = ext["scan"]
    chance = image.get("unreadable_chance")
    if chance is not None:
        title = f"{label}: scan is clear enough"
        problems = " and ".join(image.get("problems") or []) or "poor"
        if chance < scan.unreadable_limit():
            c.ok(f"scan_quality:{doc_type}", title, unreadable_chance=chance)
        elif not ext["readable"] or not ext["fields"]:
            c.fix(f"scan_quality:{doc_type}", title,
                  f"The scan model gives '{doc['filename']}' a {chance:.0%} chance of being unreadable ({problems}), "
                  "and nothing could be read from it.",
                  f"The copy of your {_lower(label)} ('{doc['filename']}') is too hard to read ({problems}). "
                  "Please upload a clear scan or a PDF from your bank or the issuing authority.",
                  unreadable_chance=chance)
        else:
            c.review(f"scan_quality:{doc_type}", title,
                     f"The scan model gives '{doc['filename']}' a {chance:.0%} chance of being unreadable ({problems}). "
                     "Fields were read from it, but a reviewer should check them against the image.",
                     unreadable_chance=chance)

    confidence = ext.get("ocr_confidence")
    if confidence is not None and confidence < OCR_MIN_CONFIDENCE:
        c.review(f"ocr_confidence:{doc_type}", f"{label}: OCR is sure of what it read",
                 f"OCR read this scan with only {confidence:.0%} average confidence. Check the values against "
                 "the image.", ocr_confidence=confidence)

    if image.get("forgery_status") == "live" and image.get("edited") is not None:
        title = f"{label}: no signs of editing"
        if image["edited"]:
            c.review(f"scan_edited:{doc_type}", title,
                     f"Part of '{doc['filename']}' was compressed differently from the rest of the image (it "
                     f"stands out {image['ela_score']:.1f}x above the page's normal level), the usual trace of "
                     "something pasted in after scanning. See the highlighted area, and confirm the details with "
                     "the issuer, on a phone number you find yourself, before paying.",
                     ela_score=image["ela_score"], ela_map=image.get("ela_map"))
        else:
            c.ok(f"scan_edited:{doc_type}", title, ela_score=image["ela_score"])


# ---------------------------------------------------------------- authenticity (ADR-0012)

SIGNATURE_REASONS = {
    "changed": "The digital signature is real, but the file was changed after it was signed{who}. Compare it "
               "with a copy downloaded from the issuer's portal before relying on it.",
    "invalid": "The file carries a digital signature that does not match its contents ({detail}): the signed "
               "bytes were altered. Ask the issuer for the document directly, on a contact you find yourself.",
    "untrusted": "The signature is mathematically sound, but its certificate{who} does not chain to a root we "
                 "trust (pinned: {roots}). It may come from a different issuer than the one named on the page.",
}


def check_authenticity(ctx: Ctx) -> list[dict]:
    """What the file's own traces say (app/authenticity.py): its digital signature, the software that made or
    changed it, whether another vendor sent the same file, and the learned score when live. These rows are
    passed, review or skipped only: they never reject a vendor and never ask the vendor for anything (a person
    looks first), so the vendor sees no reason, only that a person is checking."""
    from app import authenticity

    c = Checks("documents")
    for doc_type, doc in ctx.docs.items():
        facts = doc.get("authenticity")
        label = doc_label(ctx.country, doc_type)
        if not facts:
            continue
        if facts.get("error"):
            c.skip(f"authenticity:{doc_type}", f"{label}: file traces checked",
                   f"The file could not be inspected ({facts['error']}). The other checks ran as usual.")
            continue
        _check_signature(c, doc_type, label, facts["signature"], authenticity.root_names())
        _check_editing(c, doc_type, label, doc, facts.get("editing") or {})
        _check_reuse(c, doc_type, label, facts.get("reused_by") or [])
        _check_model(c, doc_type, label, facts.get("model") or {})
    return c.items


def _check_signature(c: Checks, doc_type: str, label: str, sig: dict, roots: list[str]):
    check_id, title = f"signature:{doc_type}", f"{label}: digital signature"
    status = sig.get("status")
    signer = sig.get("signer")
    if status == "intact":
        c.ok(check_id, title, f"Signed by {signer or 'the issuer'}; the signature checks out and nothing was "
                              "changed after signing.", signer=signer, signed_at=sig.get("signed_at"))
    elif status in SIGNATURE_REASONS:
        who = f" (by {signer})" if signer and status == "changed" else f" ({signer})" if signer else ""
        c.review(check_id, title, SIGNATURE_REASONS[status].format(
            who=who, detail=sig.get("detail") or "no detail", roots=", ".join(roots) or "none"),
                 signer=signer, status=status, coverage=sig.get("coverage"), modification=sig.get("modification"))
    elif status == "not_checked":
        c.skip(check_id, title, "The file carries a digital signature, but it could not be checked here.",
               detail=sig.get("detail"))
    elif doc_type == "tax_certificate":  # unsigned: normal for a scan or printout, so it counts for nothing
        c.skip(check_id, title, "Not digitally signed. Most uploads are scans or printouts, so this is normal "
                                "and counts for nothing either way.")


def _check_editing(c: Checks, doc_type: str, label: str, doc: dict, editing: dict):
    check_id, title = f"editing_software:{doc_type}", f"{label}: no traces of editing software"
    if editing.get("error"):
        c.skip(check_id, title, "The file's history could not be read.")
        return
    found = []
    tools = sorted({e["tool"] for e in editing.get("editors") or []})
    if tools:
        where = "; ".join(f"{e['where']}: '{e['value']}'" for e in editing["editors"][:3])
        found.append(f"it was made or saved by {', '.join(tools)} ({where})")
    if editing.get("saved_again"):
        found.append(f"it was saved {editing['saved_again']['revisions']} times (changes added on top of the "
                     "original file)")
    if editing.get("modified_after_created"):
        m = editing["modified_after_created"]
        found.append(f"it was modified {_gap_words(m['gap_minutes'])} after it was created"
                     if m['gap_minutes'] > 0 else "its creation and modification dates differ")
    if found:
        c.review(check_id, title, f"'{doc['filename']}': {'; '.join(found)}. These traces can have innocent "
                                  "causes; compare it with a copy from the issuer.",
                 tools=tools, saved_again=editing.get("saved_again"),
                 modified_after_created=editing.get("modified_after_created"))
    else:
        c.ok(check_id, title, producer=editing.get("producer"))


def _gap_words(minutes: int) -> str:
    if minutes < 120:
        return f"{minutes} minutes"
    if minutes < 48 * 60:
        return f"{round(minutes / 60)} hours"
    return f"{round(minutes / 1440)} days"


def _check_reuse(c: Checks, doc_type: str, label: str, reused: list[dict]):
    check_id, title = f"file_reuse:{doc_type}", f"{label}: not sent by another applicant"
    if reused:
        # Only run and vendor ids: a viewer sees this row, and the other vendor's details are theirs.
        others = "; ".join(f"run {r['run_id']}" + (f" (vendor {r['vendor_id']})" if r.get("vendor_id") else "")
                           + f", {r['how']}" for r in reused[:3])
        more = f" and {len(reused) - 3} more" if len(reused) > 3 else ""
        c.review(check_id, title, f"Another applicant sent this document before: {others}{more}. One company's "
                                  "certificate or letter reused by another is a sign of a borrowed identity; "
                                  "compare the two runs.", runs=[r["run_id"] for r in reused])
    else:
        c.ok(check_id, title)


def _check_model(c: Checks, doc_type: str, label: str, model: dict):
    """The learned score adds a row only when its card is live (scripts/train_models.py); in shadow it is shown
    to staff on the document and changes nothing."""
    if model.get("status") != "live" or model.get("chance") is None:
        return
    check_id, title = f"authenticity_model:{doc_type}", f"{label}: looks like an original document"
    if model.get("flagged"):
        reasons = " and ".join(model.get("reasons") or []) or "several small signs together"
        c.review(check_id, title, f"The authenticity model gives this file a {model['chance']:.0%} chance of being "
                                  f"made or touched by hand, an editor or an image generator ({reasons}). A person "
                                  "should look at it; the model alone decides nothing.", chance=model["chance"])
    else:
        c.ok(check_id, title, chance=model["chance"])


# ---------------------------------------------------------------- formats

def _check_optional_ids(c: Checks, sub: dict, country: str | None):
    """The UK company number and the LEI are optional: no row when missing, a fixable row when malformed."""
    number = get(sub, "company.registration_number")
    if country == "GB" and number and number.strip():
        value, problem = ids.validate_uk_company_number(number)
        if problem:
            c.fix("company_number_format", "Company number format",
                  "The company number given is not in the right format (it should be 8 characters).",
                  "Please check your company number; it should be 8 characters.", problem=problem)
        else:
            c.ok("company_number_format", "Company number format", value=value)
    lei = get(sub, "company.lei")
    if lei and lei.strip():
        value, problem = ids.validate_lei(lei)
        if problem:
            what = "its last two characters are check digits that don't match" if problem == "checksum" \
                else "it should be 20 letters and numbers"
            c.fix("lei_format", "LEI format", "The LEI given is not valid (it should be 20 characters with a valid check).",
                  f"Please check your LEI; {what}.", problem=problem)
        else:
            c.ok("lei_format", "LEI format", value=value)


def check_formats(ctx: Ctx) -> list[dict]:
    c = Checks("formats")
    country = ctx.country
    _check_optional_ids(c, ctx.sub, country)
    if country not in ids.TAX_VALIDATORS:
        # Only a run stored with no country: new submissions always carry one (schema.Company).
        c.skip("tax_id_format", "Tax ID format", "Country not given, so the tax ID format can't be checked.")
        return c.items

    tax_id = get(ctx.sub, "tax.tax_id")
    label = countries.tax_label(country)
    example = ids.TAX_EXAMPLES[country]
    if tax_id:
        value, problem = ids.validate_tax_id(tax_id, country)
        other_country = ids.detect_tax_country(tax_id) if problem else None
        other = ids.detect_other_id(tax_id) if problem and country == "IN" and not other_country else None
        if problem is None:
            c.ok("tax_id_format", f"{label} format and check digit", value=value)
        elif other_country and other_country != country:
            # The correction form has no country field, so the ask is for the right number; a vendor who chose
            # the wrong country starts a new submission.
            c.fix("tax_id_format", f"{label} format and check digit",
                  f"Vendor says it is registered in {COUNTRY_NAMES[country]}, but '{tax_id}' is a valid "
                  f"{ids.TAX_VALIDATORS[other_country][0]} ({COUNTRY_NAMES[other_country]}), not a {label}.",
                  f"The tax ID you gave ({tax_id}) is from {countries.COUNTRIES[other_country].name_in_text}. As a company "
                  f"registered in {countries.COUNTRIES[country].name_in_text}, please give your {label}, e.g. "
                  f"{example}.", detected_country=other_country)
        elif other:
            what = ids.OTHER_ID_NAMES[other]
            c.fix("tax_id_format", f"{label} format and check digit",
                  f"'{tax_id}' is a valid {what}, not a {label}.",
                  f"The number you gave as your {label} ({tax_id}) is your {what}, not your {label}. Your {label} "
                  f"is on your GST registration certificate and looks like {ids.TAX_EXAMPLE}"
                  + (" (your PAN is characters 3 to 12 of it)." if other == "pan" else "."),
                  detected_kind=other)
        else:
            c.fix("tax_id_format", f"{label} format and check digit",
                  f"'{tax_id}' {TAX_PROBLEMS.get(problem, 'is not valid')} for a {label}.",
                  f"Please check your {label} ({tax_id}): it {TAX_PROBLEMS.get(problem, 'is not valid')}. "
                  f"It should look like {example}.", problem=problem)

    if country == "IN" and get(ctx.sub, "tax.pan"):
        pan, problem = ids.validate_pan(get(ctx.sub, "tax.pan"))
        entity = get(ctx.sub, "company.entity_type")
        if problem:
            c.fix("pan_format", "PAN format", f"PAN '{pan}' is not in the right format.",
                  "Please check your PAN. It is 10 characters, like AAPCB1234F.")
        else:
            holder = ids.PAN_HOLDER[pan[3]]
            expected = {"company": "company", "llp": "partnership", "partnership": "partnership",
                        "sole_proprietor": "individual"}.get(entity)
            if expected and holder != expected:
                c.review("pan_format", "PAN format and holder type",
                         f"The PAN's 4th letter '{pan[3]}' means it belongs to a(n) {holder}, but the vendor "
                         f"says it is a {entity.replace('_', ' ')}. The PAN may be the owner's, not the business's.",
                         pan=pan)
            else:
                c.ok("pan_format", "PAN format and holder type", pan=pan)

    _check_bank_formats(c, ctx.sub, country)

    phone = get(ctx.sub, "contact.phone")
    if phone and not phone_ok(phone):
        c.fix("phone", "Contact phone", "The contact phone number is not in a usable format.",
              "Please check the contact phone number. It should have 7 to 15 digits (spaces and + - ( ) . are fine).")

    email = get(ctx.sub, "contact.email") or ""
    domain = email.rpartition("@")[2].lower()
    if email and "@" not in email:
        c.fix("email", "Contact email", f"'{email}' is not an email address.", "Please give a valid contact email.")
    elif domain in FREE_MAIL and get(ctx.sub, "company.entity_type") in {"company", "llp"}:
        c.warn("email", "Contact email",
               f"A registered company is using a free email address ({domain}). Common for small firms, but "
               "remittance advice will go there.")
    elif email:
        c.ok("email", "Contact email")
    return c.items


BANK_HINTS = {  # the vendor's hint after a format problem, by country and field
    ("IN", "ifsc"): "It is 11 characters, like SFHB0001234.",
    ("IN", "account_number"): "It should be 9 to 18 digits.",
    ("US", "account_number"): "It should be 4 to 17 digits.",
    ("US", "routing_number"): "It is 9 digits, printed at the bottom left of a check.",
    ("GB", "account_number"): "It should be 8 digits.",
    ("GB", "sort_code"): "It is 6 digits, like 20-00-00.",
    ("GB", "iban"): "It should be GB, 2 check digits and the account (e.g. GB29 NWBK 6016 ...).",
    ("DE", "iban"): "It should be DE, 2 check digits and the account (e.g. DE89 3704 ...).",
}


def _check_bank_formats(c: Checks, sub: dict, country: str | None = None):
    """The format of each bank field the vendor's country uses (app/countries.py), plus India's account-length
    review. A field of another country never gets here: the submission model refuses it."""
    bank = sub.get("bank") or {}
    country = country or get(sub, "company.country") or countries.DEFAULT
    checks = []
    for f in (countries.get(country).bank if countries.get(country) else ()):
        if f.validator and bank.get(f.key):
            label = f.label.replace(" (optional)", "")
            checks.append((f.key, label, countries.VALIDATORS[f.validator], bank[f.key], BANK_HINTS.get((country, f.key), "")))
    for key, label, validator, value, hint in checks:
        normalised, problem = validator(value)
        if problem:
            what = "has a typing mistake (its check digits don't match)" if problem == "checksum" else "is not in the right format"
            c.fix(f"bank_format:{key}", f"{label} format", f"{label} '{value}' {what}.",
                  f"Please check your {label} ({value}): it {what}. {hint}", problem=problem)
        else:
            c.ok(f"bank_format:{key}", f"{label} format", value=normalised)
    if country == "IN":
        _check_account_length(c, bank)


def _check_account_length(c: Checks, bank: dict):
    """A well-formed account number whose length is not one its bank uses (ids.BANK_ACCOUNT_LENGTHS). A review,
    never a request: the table may not know every kind of account a bank has opened."""
    account, problem = ids.validate_account_number(bank.get("account_number"))
    lengths = ids.expected_account_lengths(bank.get("ifsc"))
    if problem or not lengths:
        return
    title = "Account number length for this bank"
    if len(account) in lengths:
        c.ok("bank_format:account_length", title, digits=len(account))
        return
    bank_code = ids.validate_ifsc(bank.get("ifsc"))[0][:4]
    allowed = " or ".join(str(n) for n in sorted(lengths))
    c.review("bank_format:account_length", title,
             f"The account number has {len(account)} digits, but accounts at this bank (IFSC codes starting "
             f"{bank_code}) have {allowed}. It may be a typo, or an older kind of account. Check it against the bank letter.",
             digits=len(account), expected=sorted(lengths), bank_code=bank_code)


# ---------------------------------------------------------------- cross-checks

def _name_check(c: Checks, check_id: str, title: str, read: str | None, expected: str | None, where: str,
                request: str, **evidence):
    if not read or not expected:
        c.skip(check_id, title, f"Name not available on {where}.")
        return
    verdict = names.compare(read, expected)
    if verdict == "same":
        c.ok(check_id, title, read=read, expected=expected)
    elif verdict == "almost":
        c.review(check_id, title, f"The name on {where} ('{read}') is close to, but not the same as, "
                                  f"'{expected}'. A reviewer should confirm it is the same legal entity.",
                 read=read, expected=expected, **evidence)
    else:
        c.fix(check_id, title, f"The name on {where} is '{read}', but the form says '{expected}'.", request,
              read=read, expected=expected, **evidence)


def check_cross(ctx: Ctx) -> list[dict]:
    c = Checks("cross_check")
    sub, legal = ctx.sub, ctx.legal_name
    tax_doc = ctx.fields("tax_certificate")
    inc_doc = ctx.fields("incorporation_certificate")
    bank_doc = ctx.fields("bank_letter")
    ins_doc = ctx.fields("insurance_certificate")

    if tax_doc:
        _name_check(c, "name:tax_certificate", "Name on tax certificate matches form", tax_doc.get("legal_name"),
                    legal, "the tax certificate",
                    "The legal name on your tax certificate doesn't match the name on your form. Please use your "
                    "exact registered legal name, or upload the certificate for this company.")
        form_tax, doc_tax = get(sub, "tax.tax_id"), tax_doc.get("tax_id")
        if form_tax and doc_tax:
            if ids._clean(form_tax) == ids._clean(doc_tax):
                c.ok("tax_id:certificate", "Tax ID on certificate matches form", value=doc_tax)
            else:
                c.fix("tax_id:certificate", "Tax ID on certificate matches form",
                      f"The form says tax ID '{form_tax}', the certificate shows '{doc_tax}'.",
                      f"The tax ID on your form ({form_tax}) is different from the one on your certificate "
                      f"({doc_tax}). Please correct whichever is wrong.", form=form_tax, document=doc_tax)
    if inc_doc:
        _name_check(c, "name:incorporation_certificate", "Name on incorporation certificate matches form",
                    inc_doc.get("legal_name"), legal, "the certificate of incorporation",
                    "The name on your certificate of incorporation doesn't match the name on your form. Please "
                    "use your exact registered legal name.")

    if ctx.country == "IN":
        _check_india(c, ctx)

    _check_bank_holder(c, ctx, get(sub, "bank.account_holder"), "the form", "holder:form")
    if bank_doc:
        _check_bank_holder(c, ctx, bank_doc.get("account_holder"), "the bank letter", "holder:bank_letter")
        _check_bank_letter_matches(c, ctx, bank_doc)

    _check_bank_country(c, ctx)

    if ins_doc:
        _name_check(c, "name:insurance_certificate", "Insured name matches form", ins_doc.get("insured_name"),
                    legal, "the insurance certificate",
                    "The insurance certificate is not in your company's name. Please upload a certificate that "
                    "names your company as the insured.")
    return c.items


def _check_bank_country(c: Checks, ctx: Ctx):
    """An IBAN names its country in its first two letters. A UK or German vendor paid into an account in another
    country is a review (it can be a group treasury), never a request."""
    iban = get(ctx.sub, "bank.iban")
    if not iban or not ctx.country:
        return
    bank_country = ids._clean(iban)[:2]
    if bank_country != ctx.country:
        c.review("bank_country", "Bank account is in the vendor's country",
                 f"The vendor is registered in {COUNTRY_NAMES.get(ctx.country, ctx.country)} but wants to be paid "
                 f"into an account in {bank_country}. Can be legitimate (group treasury), but it is a common "
                 "payment-fraud pattern, so a reviewer should confirm why.", bank_country=bank_country)
    else:
        c.ok("bank_country", "Bank account is in the vendor's country")


def _check_india(c: Checks, ctx: Ctx):
    gstin, problem = ids.validate_gstin(get(ctx.sub, "tax.tax_id"))
    pan = ids._clean(get(ctx.sub, "tax.pan"))
    if problem:
        return
    if pan:
        if gstin[2:12] == pan:
            c.ok("pan_in_gstin", "PAN inside the GSTIN matches the PAN given", pan=pan)
        else:
            c.review("pan_in_gstin", "PAN inside the GSTIN matches the PAN given",
                     f"Characters 3-12 of a GSTIN are the holder's PAN. This GSTIN contains PAN {gstin[2:12]}, "
                     f"but the vendor gave PAN {pan}. The GSTIN and PAN belong to different taxpayers.",
                     pan_in_gstin=gstin[2:12], pan=pan)
    state = (get(ctx.sub, "company.address.state") or "").strip().lower()
    gst_state = ids.GST_STATES.get(gstin[:2])
    if state and gst_state:
        if state == gst_state:
            c.ok("gst_state", "GSTIN state matches address", state=gst_state)
        else:
            c.fix("gst_state", "GSTIN state matches address",
                  f"The GSTIN is registered in {gst_state.title()} (code {gstin[:2]}), but the address is in "
                  f"{state.title()}. GST is registered per state, so invoices from this address would carry the "
                  "wrong GSTIN.",
                  f"Your GSTIN ({gstin}) is registered in {gst_state.title()}, but your address is in "
                  f"{state.title()}. Please give the GSTIN for your {state.title()} registration, or correct the "
                  "address.", gst_state=gst_state, address_state=state)


def _check_bank_holder(c: Checks, ctx: Ctx, holder: str | None, where: str, check_id: str):
    legal = ctx.legal_name
    title = f"Account holder on {where} is the vendor"
    if not holder or not legal:
        c.skip(check_id, title, f"No account holder name on {where}.")
        return
    acceptable = [legal, get(ctx.sub, "company.trade_name")]
    if get(ctx.sub, "company.entity_type") == "sole_proprietor":
        acceptable.append(get(ctx.sub, "contact.name"))  # a proprietor's own account is normal
    verdicts = [names.compare(holder, n) for n in acceptable if n]
    if "same" in verdicts:
        c.ok(check_id, title, holder=holder)
    elif "almost" in verdicts:
        c.review(check_id, title, f"The account holder on {where} ('{holder}') is close to, but not exactly, "
                                  f"'{legal}'. A reviewer should confirm it's the same entity.", holder=holder)
    elif names.looks_like_person(holder):
        c.fix(check_id, title,
              f"The account on {where} is held by '{holder}', which looks like a private individual, not "
              f"'{legal}'. Paying a company's invoices into a personal account is a classic fraud pattern.",
              f"We can only pay into a bank account held in the name of {legal}. The account you gave is in the "
              f"name of {holder}. Please give a business account in the company's name, with a bank letter or "
              "cancelled cheque that shows it.", group="bank_holder", holder=holder)
    else:
        c.fix(check_id, title, f"The account on {where} is held by '{holder}', a different organisation from "
                               f"'{legal}'. Third-party payee accounts need a separate, signed authorisation.",
              f"The bank account you gave belongs to {holder}, not {legal}. Please give an account in your "
              "company's name.", group="bank_holder", holder=holder)


def _check_bank_letter_matches(c: Checks, ctx: Ctx, bank_doc: dict):
    bank = ctx.sub.get("bank") or {}
    compared, differences = 0, []
    for key, label in (("iban", "IBAN"), ("account_number", "account number"), ("ifsc", "IFSC"),
                       ("routing_number", "routing number"), ("sort_code", "sort code")):
        form_value, letter_value = bank.get(key), bank_doc.get(key)
        if form_value and letter_value:
            compared += 1
            if ids._clean(form_value) != ids._clean(letter_value):
                differences.append(f"{label}: form '{form_value}', letter '{letter_value}'")
    title = "Bank details on the form match the bank letter"
    if not compared:
        c.skip("bank_letter_details", title, "The bank letter shows no account details to compare.")
    elif differences:
        c.review("bank_letter_details", title,
                 "The bank details on the form differ from the bank letter (" + "; ".join(differences) + "). "
                 "This could be a typo, or someone changing where payments go. Confirm by calling the vendor on "
                 "a phone number from an independent source, not one given in this submission.",
                 differences=differences)
    else:
        c.ok("bank_letter_details", title)


# ---------------------------------------------------------------- bank-detail changes

def check_bank_change(bank: dict, country: str, letter_fields: dict, verdicts, *, sub: dict | None = None,
                      conn=None) -> list[dict]:
    """A request to change an approved vendor's bank details, under the same rules as onboarding: the bank fields
    its country needs, their formats, the account holder (form and letter), the letter's details and date, the
    IBAN's country, sanctions screening of the holder, an account another vendor already uses, and (India) the
    IFSC directory's answer (`verdicts`). `sub` is the vendor's approved submission (its name, type and
    contact); its bank is replaced by `bank`. The same check ids as onboarding, so reviewers read the same rows."""
    base = dict(sub or {})
    company = {**(base.get("company") or {}), "country": country}
    ctx = Ctx(sub={**base, "company": company, "bank": dict(bank)},
              docs={"bank_letter": {"id": None, "filename": "bank letter",
                                    "extraction": {"detected_type": "bank_letter", "fields": letter_fields or {}}}},
              conn=conn)
    c = Checks("bank_change")
    _check_required(c, ctx.sub, [p for p in required_fields(ctx.sub) if p.startswith("bank.")])
    _check_bank_formats(c, ctx.sub, country)
    _check_bank_holder(c, ctx, get(ctx.sub, "bank.account_holder"), "the form", "holder:form")
    if letter_fields:
        _check_bank_holder(c, ctx, letter_fields.get("account_holder"), "the bank letter", "holder:bank_letter")
        _check_bank_letter_matches(c, ctx, letter_fields)
    _check_bank_letter_date(c, letter_fields or {}, ctx.today)
    _check_bank_country(c, ctx)
    _screen_sanctions(c, "account holder", get(ctx.sub, "bank.account_holder"))
    if conn is not None:
        _check_shared_bank(c, ctx)
    ifsc_verdicts = [v for v in verdicts or [] if v.service == "ifsc"]
    c.items.extend(check_external(ctx, ifsc_verdicts))
    c.items.extend(check_bank_name(ctx, ifsc_verdicts))
    return c.items


# ---------------------------------------------------------------- registry and risk

def check_staff_changes(people: list[str]) -> list[dict]:
    """Security H1: a correction in which a staff member changed the bank or contact details is never approved
    by the rules alone. It goes to a reviewer, and that reviewer must be someone else (pipeline.review)."""
    c = Checks("risk")
    if people:
        c.review("staff_changed_bank_or_contact", "Bank or contact details changed by staff",
                 f"{', '.join(people)} changed the bank or contact details in a correction. Someone else must "
                 "check them against the vendor's documents and approve.", changed_by=people)
    return c.items


def check_risk(ctx: Ctx) -> list[dict]:
    c = Checks("risk")
    c.items.extend(check_registry(ctx))
    _check_vendor_master(c, ctx)
    _check_dates(c, ctx)
    return c.items


EXTERNAL_NAMES = {"vies": "EU VIES", "companies_house": "Companies House", "gleif": "GLEIF", "ifsc": "IFSC directory"}
ACTIVE_STATUS = {"companies_house": {"active"}, "gleif": {"issued"}}  # VIES and the IFSC directory give no status


SAMPLE_EXTERNAL_REASON = "Sample data — not checked against outside services."


def check_external(ctx: Ctx, verdicts: list, *, sample: bool = False) -> list[dict]:
    """What the free official services said about the vendor's identifiers. They only report facts: a row is
    passed, review or skipped, never a blocker or a request to the vendor (so the vendor is never told).
    A sample run's made-up identifiers are never sent: one skipped row per service it would have used."""
    from app import verify

    c = Checks("risk")
    if verify.mode() == "off":
        return c.items
    legal = ctx.legal_name
    for v in verdicts:
        service = EXTERNAL_NAMES[v.service]
        check_id, title = f"external:{v.service}", f"{service} check"
        if sample:
            c.skip(check_id, title, SAMPLE_EXTERNAL_REASON)
        elif v.outcome == "unknown":
            c.review(check_id, title, f"We couldn't reach {service} just now. A reviewer should check it by hand.",
                     key=v.key)
        elif v.outcome == "not_found":
            c.review(check_id, title, f"{service} has no record of {v.key}.", key=v.key)
        elif v.service == "ifsc":
            bank, _, branch = (v.name or "").partition(" – ")
            c.ok(check_id, title, bank=bank or None, branch=branch or None, key=v.key)
        elif v.status and v.service in ACTIVE_STATUS and v.status.lower() not in ACTIVE_STATUS[v.service]:
            c.review(check_id, title, f"{service} lists {v.key} as {v.status}.", key=v.key, status=v.status)
        elif not v.name:
            c.ok(check_id, title, key=v.key, name="not shared by the service")
        elif names.compare(legal, v.name) == "same":
            c.ok(check_id, title, key=v.key, name=v.name, status=v.status)
        else:
            c.review(check_id, title, f"{service} holds {v.key} under '{v.name}', not '{legal}'.",
                     key=v.key, name=v.name, status=v.status)
    return c.items


BANK_NAME_TITLE = "Bank name matches the IFSC code"


def check_bank_name(ctx: Ctx, verdicts: list, *, sample: bool = False) -> list[dict]:
    """The bank name on the form against the bank the IFSC directory gives for the IFSC code (ADR-0010).
    Only a review or a skip, never a blocker or a request: the vendor is never told, and the form fills the bank
    name from the IFSC anyway. The bank letter's bank name is not compared here. No row when the outside checks
    are off or for a sample run (its codes are made up and never sent)."""
    from app import verify
    from app.verify.ifsc import bank_and_branch

    c = Checks("risk")
    verdict = next((v for v in verdicts or [] if v.service == "ifsc"), None)
    if verify.mode() == "off" or sample or verdict is None:
        return c.items
    typed = get(ctx.sub, "bank.bank_name")
    if verdict.outcome == "unknown":
        c.review("bank_name:ifsc", BANK_NAME_TITLE,
                 f"We couldn't confirm the bank: the IFSC directory couldn't be reached for {verdict.key}"
                 + (f", so the bank name '{typed}' was typed by the vendor and not checked." if typed else ".")
                 + " Check the bank on the bank letter.", key=verdict.key, typed=typed)
        return c.items
    if verdict.outcome == "not_found":
        c.skip("bank_name:ifsc", BANK_NAME_TITLE, "The IFSC directory has no record of this code, so there is no bank "
                                                  "to compare (see the IFSC directory check).")
        return c.items
    bank, branch = bank_and_branch(verdict)
    if not bank:
        c.skip("bank_name:ifsc", BANK_NAME_TITLE, "The IFSC directory didn't give a bank name for this code.")
    elif not typed:
        c.skip("bank_name:ifsc", BANK_NAME_TITLE, f"No bank name on the form. The IFSC code is {bank}'s.")
    elif names.same_bank(typed, bank):
        c.ok("bank_name:ifsc", BANK_NAME_TITLE, typed=typed, bank=bank, branch=branch, key=verdict.key)
    else:
        c.review("bank_name:ifsc", BANK_NAME_TITLE,
                 f"The form says the bank is '{typed}', but IFSC code {verdict.key} belongs to {bank}"
                 + (f" ({branch})" if branch else "") + ". Payments go to the bank of the IFSC code, so check which "
                 "bank the account is really at, using the bank letter.", typed=typed, bank=bank, key=verdict.key)
    return c.items


def check_registry(ctx: Ctx) -> list[dict]:
    """The checks against outside lists (tax registry, sanctions). They depend on which version of
    each list was used, so they can be re-run against a past snapshot (registry.as_of)."""
    c = Checks("risk")
    legal, country, tax_id = ctx.legal_name, ctx.country, get(ctx.sub, "tax.tax_id")

    record = registry.lookup_tax_id(tax_id) if tax_id else None
    if not tax_id:
        c.skip("tax_registry", "Tax registry lookup", "No tax ID given.")
    elif record is None:
        # The country's own format rule decides "valid but not listed" (review) from "not valid" (skipped). A run
        # stored with no country has no rule, as before, so a recheck reproduces what it recorded.
        valid = ids.tax_id_valid(tax_id, country)
        if valid:
            c.review("tax_registry", "Tax registry lookup",
                     f"'{tax_id}' is a valid format but isn't in the tax registry. New registrations can take a "
                     "few weeks to appear; a reviewer should check the authority's portal.")
        else:
            c.skip("tax_registry", "Tax registry lookup", "Tax ID is not valid, so it wasn't looked up.")
    else:
        status = record["status"]
        if status != "Active":
            c.block("tax_registry", "Tax registry lookup",
                    f"The tax registry lists '{tax_id}' as {status.upper()} (since {record.get('status_date') or 'unknown'}). "
                    "We can't onboard a vendor whose tax registration is not active.",
                    registry_name=record["legal_name"], status=status)
        else:
            verdict = names.compare(legal, record["legal_name"])
            if verdict == "same":
                c.ok("tax_registry", "Tax registry lookup", registry_name=record["legal_name"], status=status)
            elif verdict == "almost":
                c.review("tax_registry", "Tax registry lookup",
                         f"The registry holds this tax ID under '{record['legal_name']}', close to but not the "
                         f"same as '{legal}'.", registry_name=record["legal_name"])
            else:
                c.block("tax_registry", "Tax registry lookup",
                        f"The tax registry says '{tax_id}' belongs to '{record['legal_name']}', not '{legal}'. "
                        "The vendor is using another business's tax registration.",
                        registry_name=record["legal_name"])

    for who, name in (("vendor", legal), ("account holder", get(ctx.sub, "bank.account_holder"))):
        _screen_sanctions(c, who, name)
    return c.items


def _screen_sanctions(c: Checks, who: str, name: str | None):
    if name:
        hit = registry.screen_sanctions(name)
        check_id = f"sanctions:{who.replace(' ', '_')}"
        title = f"Sanctions screening ({who})"
        if hit is None:
            c.ok(check_id, title, screened=name)
        elif hit[0] == "match":
            c.block(check_id, title, f"'{name}' matches '{hit[1]['name']}' on the {hit[1]['list']} watch list. "
                                     "Escalate to compliance; do not contact the vendor about the reason.",
                    list=hit[1]["list"])
        else:
            c.review(check_id, title, f"'{name}' is similar to '{hit[1]['name']}' on the {hit[1]['list']} watch "
                                      "list. Probably a different party; a compliance reviewer must clear it.",
                     list=hit[1]["list"])


def bank_shared_with_another_vendor(conn, bank: dict, country: str | None, legal_name: str | None) -> bool:
    """The "bank account not used by another vendor" rule, on its own: True when it would block. Used again
    when a bank-detail change is confirmed, in case another vendor got the account since it was requested."""
    c = Checks("bank_change")
    _check_shared_bank(c, Ctx(sub={"company": {"country": country, "legal_name": legal_name}, "bank": bank},
                              docs={}, conn=conn))
    return any(item["result"] == "failed" for item in c.items)


def _check_vendor_master(c: Checks, ctx: Ctx):
    tax_id = get(ctx.sub, "tax.tax_id")
    same_tax = registry.vendors_with_tax_id(ctx.conn, tax_id) if tax_id else []
    if same_tax:
        existing = same_tax[0]
        c.block("duplicate_vendor", "Not already a vendor",
                f"Tax ID '{tax_id}' already belongs to vendor {existing['id']} ('{existing['legal_name']}', "
                f"onboarded {existing['onboarded_at'][:10]}). Creating a second record risks paying invoices twice; "
                "update the existing vendor instead.", existing=existing["id"])
    else:
        c.ok("duplicate_vendor", "Not already a vendor")
    _check_shared_bank(c, ctx)


def _check_shared_bank(c: Checks, ctx: Ctx):
    legal = ctx.legal_name
    key = registry.bank_key(ctx.sub.get("bank") or {}, ctx.country)
    shared = [v for v in registry.vendors_with_bank(ctx.conn, key)
              if names.compare(v["legal_name"], legal) != "same"]
    if shared:
        v = shared[0]
        c.block("shared_bank_account", "Bank account not used by another vendor",
                f"This bank account is already on file for a different vendor: {v['id']} ('{v['legal_name']}'). "
                "Two unrelated vendors paid into one account is a strong fake-vendor fraud signal. Escalate to "
                "the fraud team.", existing=v["id"])
    elif key:
        c.ok("shared_bank_account", "Bank account not used by another vendor")


def _check_bank_letter_date(c: Checks, letter_fields: dict, today: datetime.date):
    letter = _date(letter_fields.get("letter_date"))
    if letter:
        age = (today - letter).days
        if age > BANK_LETTER_MAX_AGE_DAYS:
            c.fix("bank_letter_date", "Bank letter is recent",
                  f"The bank letter is dated {letter.isoformat()}, {age} days ago (limit {BANK_LETTER_MAX_AGE_DAYS}).",
                  "Your bank letter is more than 12 months old. Please upload one from the last 12 months.")
        elif age < 0:
            c.review("bank_letter_date", "Bank letter is recent",
                     f"The bank letter is dated in the future ({letter.isoformat()}). Possibly altered.")
        else:
            c.ok("bank_letter_date", "Bank letter is recent", date=letter.isoformat())


def _check_dates(c: Checks, ctx: Ctx):
    _check_bank_letter_date(c, ctx.fields("bank_letter"), ctx.today)

    if "insurance_certificate" in ctx.docs and ctx.fields("insurance_certificate"):
        expiry = _date(ctx.fields("insurance_certificate").get("expiry_date"))
        if expiry is None:
            c.review("insurance_expiry", "Insurance is valid", "Couldn't read the policy expiry date.")
        elif expiry < ctx.today:
            c.fix("insurance_expiry", "Insurance is valid",
                  f"The insurance policy expired on {expiry.isoformat()}.",
                  f"Your liability insurance certificate expired on {expiry.isoformat()}. Please upload your "
                  "current certificate.", expiry=expiry.isoformat())
        elif (expiry - ctx.today).days <= 30:
            c.warn("insurance_expiry", "Insurance is valid",
                   f"Insurance expires on {expiry.isoformat()}, within 30 days. Set a renewal reminder.")
        else:
            c.ok("insurance_expiry", "Insurance is valid", expiry=expiry.isoformat())

    incorporated = _date(ctx.fields("incorporation_certificate").get("incorporation_date"))
    spend = get(ctx.sub, "annual_spend_usd") or 0
    if incorporated:
        age = (ctx.today - incorporated).days
        if age < NEW_COMPANY_DAYS and spend >= HIGH_SPEND_USD:
            c.review("company_age", "Company track record",
                     f"Incorporated {age} days ago, but expected spend is ${spend:,.0f} a year. New companies "
                     "with large contracts are a known shell-company pattern; a reviewer should check references.")
        else:
            c.ok("company_age", "Company track record", incorporated=incorporated.isoformat())
