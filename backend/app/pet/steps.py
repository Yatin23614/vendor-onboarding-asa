"""The steps of the vendor form, the hints the form rules give for each, and the numbers the problem
spotter learns from.

Everything here reads the form and nothing else: no registry, risk, sanctions or scan-forgery check, no
stored data, no documents (only the names of the document types the vendor has attached).
The hints are vendor-facing, so none of them names an internal check or says why a check failed."""

import difflib
import re

from app import checks, ids, names
from app.schema import COUNTRY_NAMES, DOC_LABELS

STEPS = ("company", "tax", "bank", "contact", "documents")

FIELDS: dict[str, list[str]] = {
    "company": ["company.legal_name", "company.trade_name", "company.entity_type", "company.country",
                "company.registration_number", "company.address.line1", "company.address.city",
                "company.address.state", "company.address.postal_code", "company.website", "category",
                "annual_spend_usd"],
    "tax": ["tax.tax_id", "tax.pan"],
    "bank": ["bank.account_holder", "bank.bank_name", "bank.bank_country", "bank.account_number", "bank.iban",
             "bank.ifsc", "bank.routing_number", "bank.sort_code", "bank.swift"],
    "contact": ["contact.name", "contact.email", "contact.phone"],
    "documents": ["documents"],
}
STEP_OF_FIELD = {path: step for step, paths in FIELDS.items() for path in paths}

MAX_TEXT = 200
COUNTRIES = tuple(COUNTRY_NAMES)
ENTITY_TYPES = ("company", "llp", "partnership", "sole_proprietor")
CATEGORIES = ("software", "professional_services", "goods", "logistics", "facilities")
SECTION_OF_STEP = {"company": "your company details", "tax": "your tax details", "bank": "your bank details",
                   "contact": "your contact details", "documents": "your documents"}

HOLDER_HINT = "The account holder should be your company's legal name."
FREE_MAIL_HINT = ("A company email address (like accounts@yourcompany) works better than a free one, "
                  "because payment notices are sent there.")
STATE_HINT_FALLBACK = "The state in your GSTIN doesn't match the state in your address. Check both."


# ------------------------------------------------------------------ reading the form safely

def _text(value) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        value = str(value)
    if not isinstance(value, str):
        return None
    value = value.strip()[:MAX_TEXT]
    return value or None


def _set(out: dict, path: str, value) -> None:
    node = out
    parts = path.split(".")
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value


def normalize_form(form) -> dict:
    """Only the known fields, as short plain values. Anything else (wrong types, extra keys, huge text) is
    dropped, so the rules below never meet a shape they did not expect. `documents` becomes a sorted list of
    known document types (the form may carry the types as a list or as a {type: file} map)."""
    form = form if isinstance(form, dict) else {}
    out: dict = {}
    for path in (p for paths in FIELDS.values() for p in paths):
        if path == "documents":
            continue
        value = checks.get(form, path)
        if path == "annual_spend_usd":
            number = value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
            if number is None and isinstance(value, str):
                try:
                    number = float(value.replace(",", ""))
                except ValueError:
                    number = None
            if number is not None and 0 <= number < 1e12:
                _set(out, path, float(number))
            continue
        text = _text(value)
        if path == "company.country" and text:
            text = text.upper() if text.upper() in COUNTRIES else None
        elif path == "company.entity_type" and text not in ENTITY_TYPES:
            text = None
        elif path == "category" and text not in CATEGORIES:
            text = None
        elif path == "bank.bank_country" and text:
            text = text.upper()
        if text:
            _set(out, path, text)
    attached = form.get("documents")
    if isinstance(attached, dict):
        attached = list(attached)
    attached = attached if isinstance(attached, list) else []
    out["documents"] = sorted({d for d in attached if isinstance(d, str) and d in DOC_LABELS})
    return out


def is_empty(step: str, form: dict) -> bool:
    form = normalize_form(form)
    return not any(form.get("documents") if p == "documents" else checks.get(form, p) not in (None, "")
                   for p in FIELDS[step])


# ------------------------------------------------------------------ hints from the form rules

def _analysis(form: dict) -> dict[str, list[dict]]:
    """{step: [{field, text}]} from the form rules only. The checks run here are the completeness, format and
    (document-free) cross checks; their registry, risk and scan parts are never called."""
    form = normalize_form(form)
    docs = {t: {"filename": t} for t in form["documents"]}
    ctx = checks.Ctx(sub=form, docs=docs, conn=None)
    out: dict[str, list[dict]] = {s: [] for s in STEPS}

    def add(step: str, field: str, text: str):
        if not any(h["field"] == field and h["text"] == text for h in out[step]):
            out[step].append({"field": field, "text": text})

    for item in checks.check_completeness(ctx):
        if item["result"] != "failed":
            continue
        if item["id"] == "required_fields":
            for path in item["evidence"]["missing"]:
                add(STEP_OF_FIELD[path], path, f"Please fill in: {checks.FIELD_LABELS.get(path, path)}.")
        elif item["id"].startswith("doc_present:"):
            add("documents", "documents", item["request"])

    country = ctx.country
    for item in checks.check_formats(ctx):
        if item["result"] == "failed" and item["severity"] == "fixable":
            ident = item["id"]
            if ident == "tax_id_format":
                add("tax", "tax.tax_id", item["request"])
            elif ident == "pan_format":
                add("tax", "tax.pan", item["request"])
            elif ident == "email":
                add("contact", "contact.email", item["request"])
        elif item["id"] == "email" and item["result"] == "warning":
            add("contact", "contact.email", FREE_MAIL_HINT)
    if country:
        bank_items = checks.Checks("formats")
        checks._check_bank_formats(bank_items, form, country)
        for item in bank_items.items:
            if item["result"] == "failed":
                add("bank", "bank." + item["id"].split(":")[1], item["request"])

    for item in checks.check_cross(checks.Ctx(sub=form, docs={}, conn=None)):  # no documents: nothing to read
        if item["result"] != "failed" or item["severity"] != "fixable":
            continue
        if item["id"] == "holder:form":
            add("bank", "bank.account_holder", HOLDER_HINT)
        elif item["id"] == "gst_state":
            add("tax", "tax.tax_id", item["request"])
    return out


def rule_hints(step: str, form: dict) -> list[dict]:
    """[{field, text}] for one step, from the form rules only (never a registry, risk or document check)."""
    return _analysis(form)[step]


def step_problems(form: dict) -> dict[str, bool]:
    """The training label: True when the step has a rule hint. `rule_hints` already holds the vendor-fixable
    items of `check_cross` that can run without documents (the account holder, the GSTIN state), so the label
    is the rules' own verdict on the form alone. Registry, risk, sanctions and forgery items are not in it."""
    analysis = _analysis(form)
    return {step: bool(analysis[step]) for step in STEPS}


# ------------------------------------------------------------------ numbers the network learns from

def _flag(value) -> float:
    return 1.0 if value else 0.0


def _size(text: str | None, scale: float) -> float:
    return min(len(text or "") / scale, 1.0)


def _tax_problem(form: dict) -> tuple[str | None, str | None]:
    """(tax id problem code or None, the other country it is valid in) for a given tax ID."""
    country, tax_id = checks.get(form, "company.country"), checks.get(form, "tax.tax_id")
    if not tax_id or country not in ids.TAX_VALIDATORS:
        return None, None
    _, problem = ids.validate_tax_id(tax_id, country)
    other = ids.detect_tax_country(tax_id) if problem else None
    return problem, (other if other and other != country else None)


def _gst_state(form: dict) -> tuple[float, float, float]:
    """(address state known, GSTIN state known, GSTIN state differs) for a well-formed Indian GSTIN."""
    gstin, problem = ids.validate_gstin(checks.get(form, "tax.tax_id"))
    if checks.get(form, "company.country") != "IN" or problem:
        return 0.0, 0.0, 0.0
    state = (checks.get(form, "company.address.state") or "").lower()
    known = ids.GST_STATES.get(gstin[:2])
    return _flag(state), _flag(known), _flag(state and known and state != known)


def _bank_country(form: dict) -> str | None:
    iban = checks.get(form, "bank.iban")
    if iban:
        return ids._clean(iban)[:2] or None
    return (checks.get(form, "bank.bank_country") or "").upper() or None


def _missing_share(step: str, form: dict) -> float:
    needed = [p for p in checks.required_fields(form) if STEP_OF_FIELD.get(p) == step]
    return sum(not checks.get(form, p) for p in needed) / len(needed) if needed else 0.0


def _tokens(name: str | None) -> set[str]:
    return set(names.split_form(name)[0].split())


def _format_ok(validator, value, *extra) -> float:
    return _flag(value and validator(value, *extra)[1] is None)


def _company(form: dict) -> dict[str, float]:
    country, entity = checks.get(form, "company.country"), checks.get(form, "company.entity_type")
    legal = checks.get(form, "company.legal_name")
    return {
        "has_legal_name": _flag(legal), "has_trade_name": _flag(checks.get(form, "company.trade_name")),
        "has_entity_type": _flag(entity), "has_country": _flag(country),
        "has_registration_number": _flag(checks.get(form, "company.registration_number")),
        "has_address_line1": _flag(checks.get(form, "company.address.line1")),
        "has_city": _flag(checks.get(form, "company.address.city")),
        "has_state": _flag(checks.get(form, "company.address.state")),
        "has_postal_code": _flag(checks.get(form, "company.address.postal_code")),
        "has_website": _flag(checks.get(form, "company.website")), "has_category": _flag(checks.get(form, "category")),
        "has_spend": _flag(checks.get(form, "annual_spend_usd")), "missing_share": _missing_share("company", form),
        "legal_name_length": _size(legal, 60), "legal_name_has_form": _flag(legal and names.split_form(legal)[1]),
        **{f"country_{c}": _flag(country == c) for c in COUNTRIES},
        **{f"entity_{e}": _flag(entity == e) for e in ENTITY_TYPES},
    }


def _tax(form: dict) -> dict[str, float]:
    country, tax_id, pan = (checks.get(form, "company.country"), checks.get(form, "tax.tax_id"),
                            checks.get(form, "tax.pan"))
    problem, other = _tax_problem(form)
    pan_needed = country == "IN"
    gstin, gstin_problem = ids.validate_gstin(tax_id) if country == "IN" else ("", "x")
    state_known, gst_known, state_differs = _gst_state(form)
    return {
        "has_country": _flag(country), **{f"country_{c}": _flag(country == c) for c in COUNTRIES},
        "has_tax_id": _flag(tax_id), "tax_id_length": _size(tax_id, 20),
        "tax_id_needs_cleaning": _flag(tax_id and ids._clean(tax_id) != tax_id),
        "tax_id_valid": _flag(tax_id and country in ids.TAX_VALIDATORS and problem is None),
        **{f"tax_problem_{p}": _flag(problem == p) for p in ("length", "pattern", "state_code", "pan_type",
                                                              "checksum", "prefix")},
        "tax_id_valid_elsewhere": _flag(other),
        "has_pan": _flag(pan), "pan_needed": _flag(pan_needed),
        "pan_valid": _format_ok(ids.validate_pan, pan), "pan_missing_when_needed": _flag(pan_needed and not pan),
        "pan_in_gstin": _flag(pan and not gstin_problem and gstin[2:12] == ids._clean(pan)),
        "address_state_known": state_known, "gstin_state_known": gst_known, "gstin_state_differs": state_differs,
    }


def _bank(form: dict) -> dict[str, float]:
    country, bank = checks.get(form, "company.country"), form.get("bank") or {}
    holder, legal = checks.get(form, "bank.account_holder"), checks.get(form, "company.legal_name")
    a, b = _tokens(holder), _tokens(legal)
    split_h, split_l = names.split_form(holder), names.split_form(legal)
    bank_country = _bank_country(form)
    iban, ifsc, acct = bank.get("iban"), bank.get("ifsc"), bank.get("account_number")
    routing, sort = bank.get("routing_number"), bank.get("sort_code")
    return {
        **{f"country_{c}": _flag(country == c) for c in COUNTRIES},
        "has_holder": _flag(holder), "holder_overlap": len(a & b) / max(len(a | b), 1) if a and b else 0.0,
        "holder_similarity": difflib.SequenceMatcher(None, split_h[0], split_l[0]).ratio() if holder and legal else 0.0,
        "holder_person_like": _flag(holder and names.looks_like_person(holder)),
        "holder_form_differs": _flag(holder and legal and split_h[1] and split_l[1] and split_h[1] != split_l[1]),
        "holder_is_contact_name": _flag(holder and checks.get(form, "contact.name")
                                        and names.compare(holder, checks.get(form, "contact.name")) == "same"),
        "is_sole_proprietor": _flag(checks.get(form, "company.entity_type") == "sole_proprietor"),
        "has_bank_name": _flag(bank.get("bank_name")), "has_bank_country": _flag(bank_country),
        "bank_country_differs": _flag(bank_country and country and bank_country != country),
        "has_iban": _flag(iban), "iban_valid": _format_ok(ids.validate_iban, iban),
        "iban_country_differs": _flag(iban and country and ids._clean(iban)[:2] != country),
        "has_ifsc": _flag(ifsc), "ifsc_valid": _format_ok(ids.validate_ifsc, ifsc),
        "has_account_number": _flag(acct),
        "account_valid": _flag(acct and country in ids.ACCOUNT_LENGTHS
                               and ids.validate_account_number(acct, country)[1] is None),
        "has_routing": _flag(routing), "routing_valid": _format_ok(ids.validate_routing, routing),
        "has_sort_code": _flag(sort), "sort_code_valid": _format_ok(ids.validate_sort_code, sort),
        "missing_share": _missing_share("bank", form),
    }


def _contact(form: dict) -> dict[str, float]:
    email = checks.get(form, "contact.email") or ""
    domain = email.rpartition("@")[2].lower()
    site = re.sub(r"^https?://|^www\.", "", (checks.get(form, "company.website") or "").lower()).split("/")[0]
    company_like = checks.get(form, "company.entity_type") in {"company", "llp"}
    free = "@" in email and domain in checks.FREE_MAIL
    return {
        "has_name": _flag(checks.get(form, "contact.name")), "has_email": _flag(email),
        "email_has_at": _flag("@" in email), "email_length": _size(email, 60), "email_is_free_mail": _flag(free),
        "entity_is_company_or_llp": _flag(company_like), "free_mail_and_company": _flag(free and company_like),
        "email_domain_matches_website": _flag(domain and site and domain == site),
        "has_phone": _flag(checks.get(form, "contact.phone")),
        "phone_digits": min(len(re.sub(r"\D", "", checks.get(form, "contact.phone") or "")) / 15, 1.0),
        "missing_share": _missing_share("contact", form),
    }


def _documents(form: dict) -> dict[str, float]:
    attached = set(form["documents"])
    needed = checks.required_documents(form)
    country, entity = checks.get(form, "company.country"), checks.get(form, "company.entity_type")
    out = {
        "attached_count": len(attached) / 4, "required_count": len(needed) / 4,
        "attached_share_of_required": len(attached & set(needed)) / len(needed),
        "missing_share": len(set(needed) - attached) / len(needed),
        "needs_insurance": _flag("insurance_certificate" in needed),
        "entity_needs_incorporation": _flag("incorporation_certificate" in needed),
        "has_country": _flag(country), "has_entity_type": _flag(entity),
        **{f"country_{c}": _flag(country == c) for c in COUNTRIES},
    }
    for doc in DOC_LABELS:
        out[f"attached_{doc}"] = _flag(doc in attached)
        out[f"required_{doc}"] = _flag(doc in needed)
        out[f"missing_{doc}"] = _flag(doc in needed and doc not in attached)
    return out


_BUILDERS = {"company": _company, "tax": _tax, "bank": _bank, "contact": _contact, "documents": _documents}

FEATURES: dict[str, list[str]] = {
    "company": sorted(_company({"documents": []})),
    "tax": sorted(_tax({"documents": []})),
    "bank": sorted(_bank({"documents": []})),
    "contact": sorted(_contact({"documents": []})),
    "documents": sorted(_documents({"documents": []})),
}
assert all(len(v) <= 30 for v in FEATURES.values())
INPUTS = sorted(f"{step}.{name}" for step in STEPS for name in FEATURES[step])


def step_features(step: str, form: dict) -> dict[str, float]:
    """The numbers for one step, exactly the names in FEATURES[step]. Reads only the form."""
    values = _BUILDERS[step](normalize_form(form))
    return {name: float(values[name]) for name in FEATURES[step]}


def all_features(form: dict) -> dict[str, float]:
    """Every step's numbers in one dict, each name prefixed `step.`, in sorted key order."""
    form = normalize_form(form)
    merged = {f"{step}.{name}": float(value) for step in STEPS for name, value in _BUILDERS[step](form).items()}
    return {k: merged[k] for k in INPUTS}
