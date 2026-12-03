"""The four countries we onboard, in one place (ADR-0011).

A vendor picks its country of registration first; the rest of the form follows that country: the tax-ID
fields, the bank fields and the documents (their names, and which are needed). The rules engine (checks.py),
the submission model (schema.py), the outside checks (pipeline.fetch_verdicts), the live document check
(doccheck.py) and the forms all read this table instead of having their own `if country == ...` branches.

The frontend reads the same table from `frontend/src/countries.json` (written by `python -m scripts.export_countries`
and kept in step by tests/test_countries.py).

Every country uses the same four kinds of document (the readers know these four), so what differs per country
is the document's name, its hint and when it is needed.
"""

from dataclasses import dataclass, field

from app import ids


@dataclass(frozen=True)
class Field:
    key: str            # the form key, also the last part of `path`
    path: str           # where it lives in the submission
    label: str
    hint: str = ""
    required: bool = True
    validator: str | None = None   # a name in VALIDATORS; None for free text
    required_unless: str | None = None  # not needed when this other form key is filled (UK: an IBAN instead)
    example: str = ""


@dataclass(frozen=True)
class Document:
    key: str            # one of schema.DocType
    label: str
    hint: str
    # always | entity (needed for the entity types in `entities`) | insurance (needed for some categories or a
    # large spend, see checks.required_documents)
    when: str = "always"
    entities: tuple[str, ...] = ()


@dataclass(frozen=True)
class Country:
    code: str
    name: str            # "India"
    name_in_text: str    # "India", "the United Kingdom": for use inside a sentence
    company: tuple[Field, ...]
    tax: tuple[Field, ...]
    bank: tuple[Field, ...]
    documents: tuple[Document, ...]
    verifiers: tuple[str, ...] = field(default=())  # outside checks for this country (GLEIF is for any LEI)


VALIDATORS = {
    "gstin": ids.validate_gstin, "pan": ids.validate_pan, "ein": ids.validate_ein, "gb_vat": ids.validate_gb_vat,
    "de_vat": ids.validate_de_vat, "ifsc": ids.validate_ifsc, "iban": ids.validate_iban,
    "routing_number": ids.validate_routing, "sort_code": ids.validate_sort_code,
    "uk_company_number": ids.validate_uk_company_number,
    "account_number:IN": lambda v: ids.validate_account_number(v, "IN"),
    "account_number:US": lambda v: ids.validate_account_number(v, "US"),
    "account_number:GB": lambda v: ids.validate_account_number(v, "GB"),
}

COMPANY_OR_LLP = ("company", "llp")
INSURANCE_HINT = "Needed for logistics and facilities vendors, or an expected spend of $250,000 a year or more."

COUNTRIES: dict[str, Country] = {
    "IN": Country(
        code="IN", name="India", name_in_text="India",
        company=(),
        tax=(
            Field("tax_id", "tax.tax_id", "GSTIN", "15 characters, on your GST registration certificate.",
                  validator="gstin", example=ids.TAX_EXAMPLES["IN"]),
            Field("pan", "tax.pan", "PAN", "10 characters, like AAPCB1234F. It is also characters 3 to 12 of your GSTIN.",
                  validator="pan", example="AAPCB1234F"),
        ),
        bank=(
            Field("account_number", "bank.account_number", "Account number", "9 to 18 digits.",
                  validator="account_number:IN"),
            Field("ifsc", "bank.ifsc", "IFSC code", "11 characters, like SFHB0001234.", validator="ifsc"),
        ),
        documents=(
            Document("tax_certificate", "GST registration certificate",
                     "Form GST REG-06, as downloaded from the GST portal."),
            Document("incorporation_certificate", "Certificate of incorporation",
                     "Issued by the Registrar of Companies (MCA). Needed for a company or an LLP.",
                     when="entity", entities=COMPANY_OR_LLP),
            Document("bank_letter", "Bank letter or cancelled cheque",
                     "On the bank's letterhead, from the last 12 months, showing the account holder, account number and IFSC."),
            Document("insurance_certificate", "Liability insurance certificate", INSURANCE_HINT, when="insurance"),
        ),
        verifiers=("ifsc",),
    ),
    "US": Country(
        code="US", name="United States", name_in_text="the United States",
        company=(),
        tax=(
            Field("tax_id", "tax.tax_id", "EIN", "Employer Identification Number: 9 digits, like 12-3456789.",
                  validator="ein", example=ids.TAX_EXAMPLES["US"]),
        ),
        bank=(
            Field("account_number", "bank.account_number", "Account number", "4 to 17 digits.",
                  validator="account_number:US"),
            Field("routing_number", "bank.routing_number", "ABA routing number",
                  "9 digits, printed at the bottom left of a check.", validator="routing_number"),
        ),
        documents=(
            Document("tax_certificate", "Form W-9 or IRS EIN letter",
                     "A signed Form W-9, or the IRS letter that gave you your EIN (CP 575)."),
            Document("incorporation_certificate", "Articles of incorporation or organization",
                     "Filed with your state (a certificate of formation is fine). Needed for a company or an LLC.",
                     when="entity", entities=COMPANY_OR_LLP),
            Document("bank_letter", "Bank letter or voided check",
                     "From the last 12 months, showing the account holder, account number and routing number."),
            Document("insurance_certificate", "Certificate of insurance (COI)", INSURANCE_HINT, when="insurance"),
        ),
    ),
    "GB": Country(
        code="GB", name="United Kingdom", name_in_text="the United Kingdom",
        company=(
            Field("registration_number", "company.registration_number", "Company number (Companies House)",
                  "8 characters, on your certificate of incorporation, e.g. 00000006 or SC123456.",
                  required=False, validator="uk_company_number"),
        ),
        tax=(
            Field("tax_id", "tax.tax_id", "UK VAT number", "GB and 9 digits, on your VAT registration certificate.",
                  validator="gb_vat", example=ids.TAX_EXAMPLES["GB"]),
        ),
        bank=(
            Field("account_number", "bank.account_number", "Account number", "8 digits.",
                  validator="account_number:GB", required_unless="iban"),
            Field("sort_code", "bank.sort_code", "Sort code", "6 digits, like 20-00-00.", validator="sort_code",
                  required_unless="iban"),
            Field("iban", "bank.iban", "IBAN (optional)", "GB, 2 check digits and 18 letters and digits.",
                  required=False, validator="iban"),
        ),
        documents=(
            Document("tax_certificate", "VAT registration certificate", "The certificate HMRC sent you (VAT4)."),
            Document("incorporation_certificate", "Certificate of incorporation",
                     "From Companies House. Needed for a limited company or an LLP.",
                     when="entity", entities=COMPANY_OR_LLP),
            Document("bank_letter", "Bank letter",
                     "On the bank's letterhead, from the last 12 months, showing the account name, sort code and account number."),
            Document("insurance_certificate", "Public liability insurance certificate", INSURANCE_HINT,
                     when="insurance"),
        ),
        verifiers=("companies_house",),
    ),
    "DE": Country(
        code="DE", name="Germany", name_in_text="Germany",
        company=(),
        tax=(
            Field("tax_id", "tax.tax_id", "German VAT ID (USt-IdNr.)", "DE and 9 digits, like DE123456789.",
                  validator="de_vat", example=ids.TAX_EXAMPLES["DE"]),
        ),
        bank=(
            Field("iban", "bank.iban", "IBAN", "DE, 2 check digits and 18 digits (22 characters).", validator="iban"),
            Field("swift", "bank.swift", "BIC / SWIFT", "8 or 11 letters and digits.", required=False),
        ),
        documents=(
            Document("tax_certificate", "VAT ID confirmation letter",
                     "The letter from the Federal Central Tax Office (BZSt) that gave you your USt-IdNr."),
            Document("incorporation_certificate", "Commercial register extract (Handelsregisterauszug)",
                     "A current extract from the Handelsregister. Needed for a GmbH, an AG, a partnership or a PartG.",
                     when="entity", entities=("company", "llp", "partnership")),
            Document("bank_letter", "Bank confirmation letter (Bankbestätigung)",
                     "From the last 12 months, showing the account holder and the IBAN."),
            Document("insurance_certificate", "Liability insurance certificate (Betriebshaftpflicht)", INSURANCE_HINT,
                     when="insurance"),
        ),
        verifiers=("vies",),
    ),
}
CODES = tuple(COUNTRIES)
DEFAULT = "IN"  # an empty country is India (ADR-0011): the forms and API clients of the India-only release send none

# Bank fields every country has. Everything else in `bank` belongs to a country.
COMMON_BANK_KEYS = ("account_holder", "bank_name")
# Every country-specific bank key any country uses (the Bank model has these fields).
ALL_BANK_KEYS = tuple(dict.fromkeys(f.key for c in COUNTRIES.values() for f in c.bank))
ALL_TAX_KEYS = tuple(dict.fromkeys(f.key for c in COUNTRIES.values() for f in c.tax))


def get(code: str | None) -> Country | None:
    return COUNTRIES.get((code or "").upper()) if isinstance(code, str) else None


def name(code: str | None) -> str | None:
    country = get(code)
    return country.name if country else None


def tax_field(code: str | None) -> Field | None:
    country = get(code)
    return next((f for f in country.tax if f.key == "tax_id"), None) if country else None


def tax_label(code: str | None) -> str:
    """The tax ID's name for a country ("GSTIN", "EIN" ...), or "Tax ID" when the country is unknown."""
    found = tax_field(code)
    return found.label if found else "Tax ID"


def validate(f: Field, value) -> tuple[str, str | None]:
    return VALIDATORS[f.validator](value)


def fields(code: str | None) -> tuple[Field, ...]:
    country = get(code)
    return (country.company + country.tax + country.bank) if country else ()


def required_paths(code: str | None, sub: dict) -> list[str]:
    """The country's tax and bank fields a submission must fill (company-step extras are optional)."""
    country = get(code)
    if country is None:
        return []
    bank = sub.get("bank") if isinstance(sub.get("bank"), dict) else {}
    out = []
    for f in country.tax + country.bank:
        if not f.required:
            continue
        if f.required_unless and str(bank.get(f.required_unless) or "").strip():
            continue
        out.append(f.path)
    return out


def document(code: str | None, doc_type: str) -> Document | None:
    country = get(code)
    return next((d for d in country.documents if d.key == doc_type), None) if country else None


def doc_types(code: str | None) -> tuple[str, ...]:
    country = get(code)
    return tuple(d.key for d in country.documents) if country else ()


def doc_label(code: str | None, doc_type: str, generic: dict | None = None) -> str:
    """A document's name in this country, or the generic name (schema.DOC_LABELS) when the country is unknown."""
    found = document(code, doc_type)
    if found:
        return found.label
    from app.schema import DOC_LABELS

    return (generic or DOC_LABELS).get(doc_type, doc_type)


def doc_labels(code: str | None) -> dict[str, str]:
    from app.schema import DOC_LABELS

    return {k: doc_label(code, k) for k in DOC_LABELS}


LABEL_OF_KEY = {"account_number": "account number", "ifsc": "IFSC code", "routing_number": "ABA routing number",
                "sort_code": "sort code", "iban": "IBAN", "swift": "BIC / SWIFT", "pan": "PAN"}


def foreign_fields(code: str | None, sub: dict) -> list[str]:
    """Plain sentences for every filled tax or bank field that the chosen country doesn't use, e.g. an IFSC code
    for a German company. Empty when everything belongs to the country."""
    country = get(code)
    if country is None:
        return []
    allowed_bank = {f.key for f in country.bank} | set(COMMON_BANK_KEYS)
    allowed_tax = {f.key for f in country.tax}
    problems = []
    for section, allowed in (("tax", allowed_tax), ("bank", allowed_bank)):
        values = sub.get(section) if isinstance(sub.get(section), dict) else {}
        for key, value in values.items():
            if key in allowed or value is None or (isinstance(value, str) and not value.strip()):
                continue
            what = LABEL_OF_KEY.get(key, key.replace("_", " "))
            article = "An" if what[0].lower() in "aeiou" else "A"
            problems.append(f"{article} {what} is not used for a company registered in {country.name_in_text}. "
                            f"Please leave it empty, or choose the right country.")
    return problems


def export() -> dict:
    """The table as plain JSON for the frontend (frontend/src/countries.json)."""
    def field_json(f: Field) -> dict:
        out = {"key": f.key, "path": f.path, "label": f.label, "hint": f.hint, "required": f.required}
        if f.validator:
            out["validator"] = f.validator.split(":")[0]
        if f.required_unless:
            out["required_unless"] = f.required_unless
        if f.example:
            out["example"] = f.example
        return out

    return {code: {"code": c.code, "name": c.name, "name_in_text": c.name_in_text,
                   "company": [field_json(f) for f in c.company], "tax": [field_json(f) for f in c.tax],
                   "bank": [field_json(f) for f in c.bank],
                   "documents": [{"key": d.key, "label": d.label, "hint": d.hint, "when": d.when,
                                  **({"entities": list(d.entities)} if d.entities else {})} for d in c.documents]}
            for code, c in COUNTRIES.items()}
