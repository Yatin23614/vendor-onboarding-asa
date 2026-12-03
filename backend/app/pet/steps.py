"""The steps of the vendor form, the hints the form rules give for each, and the numbers the problem
spotter learns from.

Everything here reads the form and nothing else: no registry, risk, sanctions or scan-forgery check, no
stored data, no documents (only the names of the document types the vendor has attached).
The hints are vendor-facing, so none of them names an internal check or says why a check failed."""

import re

from app import checks, ids, names
from app.schema import COUNTRY_NAMES, DOC_LABELS

STEPS = ("company", "tax", "bank", "contact", "documents")

FIELDS: dict[str, list[str]] = {
    "company": ["company.country", "company.legal_name", "company.trade_name", "company.entity_type",
                "company.registration_number", "company.address.line1", "company.address.city",
                "company.address.state", "company.address.postal_code", "company.website", "category",
                "annual_spend_usd"],
    "tax": ["tax.tax_id", "tax.pan"],
    "bank": ["bank.account_holder", "bank.bank_name", "bank.account_number", "bank.iban", "bank.ifsc",
             "bank.routing_number", "bank.sort_code", "bank.swift"],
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
                add(STEP_OF_FIELD[path], path, f"Please fill in: {checks.field_label(path, ctx.country)}.")
        elif item["id"].startswith("doc_present:"):
            add("documents", "documents", item["request"])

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
    bank_items = checks.Checks("formats")
    checks._check_bank_formats(bank_items, form)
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
#
# Raw signals only: lengths, counts of digits, letters and spaces, which values are present, one-hots of
# the vendor's own choices, and how much two names share. None of them is the answer of a validator or a
# rule (no check digit, no "valid" flag, no required-field or required-document list, no state-code lookup),
# so the network has to learn what the rules look for. The one allowed lookup is whether the email domain
# is a free-mail domain, which is a plain fact about the text.

STATE_NAMES = ("maharashtra", "karnataka", "tamil nadu", "delhi", "gujarat", "telangana", "uttar pradesh",
               "west bengal", "haryana", "kerala")
SPEND_BANDS = ((0, "none"), (1, "under25k"), (25_000, "under100k"), (100_000, "under250k"), (250_000, "250k_up"))


def _flag(value) -> float:
    return 1.0 if value else 0.0


def _one_hot(prefix: str, value, options) -> dict[str, float]:
    return {f"{prefix}_{o}": _flag(value == o) for o in options}


def _shape(prefix: str, text: str | None, scale: float) -> dict[str, float]:
    """Length, digits, letters and spaces of one field, each as a share of `scale` characters (max 1)."""
    text = text or ""
    return {f"{prefix}_length": min(len(text) / scale, 1.0),
            f"{prefix}_digits": min(sum(c.isdigit() for c in text) / scale, 1.0),
            f"{prefix}_letters": min(sum(c.isalpha() for c in text) / scale, 1.0),
            f"{prefix}_spaces": min(sum(c.isspace() or c in "-./" for c in text) / scale, 1.0)}


def _words(text: str | None) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def _overlap(a: str | None, b: str | None) -> float:
    x, y = _words(a), _words(b)
    return len(x & y) / len(x | y) if x and y else 0.0


def _spend_band(form: dict) -> str:
    spend = checks.get(form, "annual_spend_usd") or 0
    return [name for low, name in SPEND_BANDS if spend >= low][-1] if spend else "none"


def _tax_prefix(text: str | None) -> str:
    clean = re.sub(r"[\s\-./]", "", text or "").upper()
    if not clean:
        return "none"
    if clean[:2] in ("GB", "DE"):
        return clean[:2]
    return "digits" if clean[:2].isdigit() else "other"  # a GSTIN starts with its 2-digit state code; a PAN doesn't


def _iban_prefix(text: str | None) -> str:
    clean = re.sub(r"[\s\-./]", "", text or "").upper()
    return "none" if not clean else clean[:2] if clean[:2] in ("DE", "GB") else "other"


def _company(form: dict) -> dict[str, float]:
    g = lambda p: checks.get(form, p)  # noqa: E731
    return {
        **{f"has_{n}": _flag(g(p)) for n, p in (("legal_name", "company.legal_name"), ("entity_type", "company.entity_type"),
                                                  ("country", "company.country"), ("address_line1", "company.address.line1"),
                                                  ("city", "company.address.city"), ("postal_code", "company.address.postal_code"),
                                                  ("category", "category"))},
        **_shape("legal_name", g("company.legal_name"), 60), "postal_code_length": min(len(g("company.address.postal_code") or "") / 10, 1.0),
        **_one_hot("country", g("company.country"), COUNTRIES), **_one_hot("entity", g("company.entity_type"), ENTITY_TYPES),
        **_one_hot("category", g("category"), CATEGORIES),
    }


def _tax(form: dict) -> dict[str, float]:
    g = lambda p: checks.get(form, p)  # noqa: E731
    tax_id = g("tax.tax_id")
    clean = re.sub(r"[\s\-./]", "", tax_id or "")
    state = (g("company.address.state") or "").lower()
    return {
        **_one_hot("country", g("company.country"), COUNTRIES), **_shape("tax_id", tax_id, 20),
        **_one_hot("tax_prefix", _tax_prefix(tax_id), ("none", "GB", "DE", "digits", "other")),
        "tax_prefix_number": int(clean[:2]) / 100 if clean[:2].isdigit() else 0.0,
        **{k: v for k, v in _shape("pan", g("tax.pan"), 12).items() if k != "pan_spaces"},
        "has_pan": _flag(g("tax.pan")),
        **_one_hot("state", state, STATE_NAMES), "state_other": _flag(state and state not in STATE_NAMES),
    }


def _bank(form: dict) -> dict[str, float]:
    g = lambda p: checks.get(form, p)  # noqa: E731
    holder, bank = g("bank.account_holder"), form.get("bank") or {}
    return {
        **_one_hot("country", g("company.country"), COUNTRIES),
        **_one_hot("iban_prefix", _iban_prefix(bank.get("iban")), ("DE", "GB", "other")),
        "has_holder": _flag(holder), "holder_length": min(len(holder or "") / 60, 1.0), "holder_words": min(len(_words(holder)) / 8, 1.0),
        "holder_overlap_legal_name": _overlap(holder, g("company.legal_name")),
        "holder_overlap_contact_name": _overlap(holder, g("contact.name")),
        "is_sole_proprietor": _flag(g("company.entity_type") == "sole_proprietor"),
        "iban_length": min(len(bank.get("iban") or "") / 34, 1.0), "ifsc_length": min(len(bank.get("ifsc") or "") / 11, 1.0),
        "ifsc_fifth_is_zero": _flag((bank.get("ifsc") or "")[4:5] == "0"),
        "account_number_length": min(len(bank.get("account_number") or "") / 18, 1.0),
        "account_number_digits": min(sum(c.isdigit() for c in bank.get("account_number") or "") / 18, 1.0),
        "account_number_letters": min(sum(c.isalpha() for c in bank.get("account_number") or "") / 18, 1.0),
        "routing_length": min(len(bank.get("routing_number") or "") / 9, 1.0),
        "sort_code_length": min(len(bank.get("sort_code") or "") / 8, 1.0),
        "iban_digits": min(sum(c.isdigit() for c in bank.get("iban") or "") / 34, 1.0),
    }


def _contact(form: dict) -> dict[str, float]:
    g = lambda p: checks.get(form, p)  # noqa: E731
    email = g("contact.email") or ""
    domain = email.rpartition("@")[2].lower()
    site = re.sub(r"^https?://|^www\.", "", (g("company.website") or "").lower()).split("/")[0]
    return {
        "has_name": _flag(g("contact.name")), **_shape("email", email, 60), "email_at_signs": min(email.count("@") / 2, 1.0),
        "email_domain_is_free_mail": _flag("@" in email and domain in checks.FREE_MAIL),
        "email_domain_is_website": _flag(domain and site and domain == site),
        **_one_hot("entity", g("company.entity_type"), ENTITY_TYPES),
        **{k: v for k, v in _shape("phone", g("contact.phone"), 15).items() if k in ("phone_length", "phone_digits")},
    }


def _documents(form: dict) -> dict[str, float]:
    g = lambda p: checks.get(form, p)  # noqa: E731
    attached = set(form["documents"])
    return {
        "attached_count": len(attached) / 4, **{f"attached_{d}": _flag(d in attached) for d in DOC_LABELS},
        **_one_hot("country", g("company.country"), COUNTRIES), **_one_hot("entity", g("company.entity_type"), ENTITY_TYPES), **_one_hot("category", g("category"), CATEGORIES),
        **_one_hot("spend", _spend_band(form), [name for _, name in SPEND_BANDS]),
    }


_BUILDERS = {"company": _company, "tax": _tax, "bank": _bank, "contact": _contact, "documents": _documents}

FEATURES: dict[str, list[str]] = {step: sorted(_BUILDERS[step]({"documents": []})) for step in STEPS}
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
