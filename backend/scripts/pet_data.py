"""Training rows for Pip's problem spotter: the 9 sample submissions, changed at random.

Each row is (form, labels): the form the way the vendor portal sends it (documents as a list of the
types attached, never files) and, per step, whether the form rules find a problem with it
(`steps.step_problems`). Fixed seed, so the same seed gives the same rows.

Some changes only matter in combination with other fields: a holder name is a problem for a company but
not for a sole proprietor who banks in their own name; a PAN typed into the GSTIN box only looks right
until its length is counted; a country change breaks the tax ID format and the bank fields that are asked for
(ADR-0011); a different entity type or category changes which documents are needed.
All names, numbers and addresses here are made up."""

import copy
import json
import random
from pathlib import Path

from app import ids
from app.pet import steps

SAMPLES = Path(__file__).resolve().parent.parent / "samples"

OTHER_COMPANIES = ["Harbourlight Trading Co", "Rivermist Traders LLP", "Oakfield Supplies Ltd", "Zenith Cargo Services",
                   "Pinecrest Industrial Pvt Ltd", "Lumen Print Works Pvt Ltd", "Tidewater Office Goods LLP",
                   "Lumen Print Works GmbH", "Tidewater Office Goods LLC"]
PEOPLE = ["Rajesh Patil", "Anita Rao", "Vikram Shah", "Sara Thomas", "Ravi Menon", "Neha Gupta", "Tom Becker",
          "Claire Dubois"]
FREE_DOMAINS = ["gmail.com", "yahoo.com", "outlook.com", "rediffmail.com"]
STATES = list(ids.GST_STATES.values())
IBAN_COUNTRIES = ["DE", "GB", "FR", "NL", "ES", "IT", "IE"]


# The split is by base sample, fixed here before any training: a held-out form is built from a vendor the
# network never saw in any version. Every country (IN, US, GB, DE), the sole proprietor and the personal-account
# bank problem stay in training; the held-out four are the PAN-in-the-GSTIN-box vendor, the edited bank letter,
# the blurry photo and the German vendor with a UK VAT number.
HELD_OUT_BASES = ("04_edge_wrong_type_tax_id", "08_edge_edited_scan", "09_edge_blurry_photo",
                  "12_edge_wrong_country_tax_id")
TRAIN_BASES = ("01_happy_india", "02_happy_india_scanned", "03_edge_personal_bank_account",
               "05_edge_borrowed_gstin", "06_edge_shared_bank_account", "07_edge_wrong_document",
               "10_happy_germany_scanned", "11_edge_personal_bank_account_uk", "13_edge_shared_bank_account_us",
               "14_edge_edited_scan_uk")


def base_forms(only: tuple[str, ...] | None = None) -> list[dict]:
    forms = []
    for path in sorted(SAMPLES.glob("*/submission.json")):
        if only is not None and path.parent.name not in only:
            continue
        form = json.loads(path.read_text())
        form["documents"] = sorted(form.get("documents") or {})  # names only, never files
        forms.append(form)
    return forms


def _fields(form: dict, step_names=None) -> list[str]:
    return [p for s in (step_names or steps.STEPS) for p in steps.FIELDS[s] if p != "documents"]


def _get(form: dict, path: str):
    node = form
    for part in path.split("."):
        node = node.get(part) if isinstance(node, dict) else None
    return node


def _put(form: dict, path: str, value) -> None:
    parts = path.split(".")
    node = form
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    if value is None:
        node.pop(parts[-1], None)
    else:
        node[parts[-1]] = value


def _swap_two(text: str, rng: random.Random) -> str:
    idx = [i for i in range(len(text) - 1) if text[i] != text[i + 1] and text[i].isalnum() and text[i + 1].isalnum()]
    if not idx:
        return text
    i = rng.choice(idx)
    return text[:i] + text[i + 1] + text[i] + text[i + 2:]


def _present(form: dict, paths: list[str]) -> list[str]:
    return [p for p in paths if _get(form, p)]


# Every perturbation changes the form in place. Each is a made-up, realistic slip (or a harmless
# re-typing) a vendor could make.

def drop_field(form, rng):
    path = rng.choice(_present(form, _fields(form)) or ["contact.phone"])
    _put(form, path, None)


def drop_required_field(form, rng):
    from app import checks
    path = rng.choice(_present(form, [p for p in checks.required_fields(form) if p != "company.country"]) or ["category"])
    _put(form, path, None)


def swap_digits(form, rng):
    paths = _present(form, ["tax.tax_id", "tax.pan", "bank.account_number", "bank.iban", "bank.ifsc",
                            "bank.routing_number", "bank.sort_code", "company.address.postal_code"])
    if paths:
        path = rng.choice(paths)
        _put(form, path, _swap_two(_get(form, path), rng))


def wrong_check_digit(form, rng):
    tax = _get(form, "tax.tax_id")
    iban = _get(form, "bank.iban")
    routing = _get(form, "bank.routing_number")
    options = [p for p, v in (("tax.tax_id", tax), ("bank.iban", iban), ("bank.routing_number", routing)) if v]
    if not options:
        return
    path = rng.choice(options)
    clean = ids._clean(_get(form, path))
    if path == "bank.iban":
        digits = f"{(int(clean[2:4]) + rng.randint(1, 90)) % 97:02d}"
        _put(form, path, clean[:2] + digits + clean[4:])
    else:
        last = clean[-1]
        alphabet = "0123456789" if last.isdigit() else ids.ALPHABET[10:]
        _put(form, path, clean[:-1] + rng.choice([c for c in alphabet if c != last]))


def iban_from_another_country(form, rng):
    if _get(form, "company.country") not in ("GB", "DE"):
        return  # only a UK or German form has an IBAN field
    country = rng.choice([c for c in IBAN_COUNTRIES if c != _get(form, "company.country")])
    length = ids.IBAN_LENGTHS[country]
    bban = "".join(rng.choice("0123456789") for _ in range(length - 4))
    _put(form, "bank.iban", country + ids.iban_check_digits(country, bban) + bban)


def change_country(form, rng):
    _put(form, "company.country", rng.choice([c for c in steps.COUNTRIES if c != _get(form, "company.country")]))


def other_number_in_gstin_box(form, rng):
    """The PAN (or the company's CIN) typed where the GSTIN goes."""
    if _get(form, "company.country") != "IN":
        return
    pan = _get(form, "tax.pan") or "AAPCB4821K"
    _put(form, "tax.tax_id", pan if rng.random() < 0.7 else rng.choice(["U63030MH2019PTC324519", "U72200KA2020PTC138451"]))


def bank_number_slip(form, rng):
    """An IFSC with a letter O for its 5th character, or an account number a few digits short or long."""
    ifsc, account = _get(form, "bank.ifsc"), _get(form, "bank.account_number")
    if ifsc and (not account or rng.random() < 0.5):
        clean = ids._clean(ifsc)
        _put(form, "bank.ifsc", clean[:4] + "O" + clean[5:] if len(clean) > 5 else clean + "0")
    elif account:
        clean = ids._clean(account)
        _put(form, "bank.account_number", clean[:rng.randint(4, 8)] if rng.random() < 0.5 else clean + "4471902266")


def holder_changed(form, rng):
    legal = _get(form, "company.legal_name") or "Example Co Ltd"
    kind = rng.choice(["other_company", "person", "other_company", "person", "typo", "legal_form", "plain", "shout"])
    if kind == "other_company":
        value = rng.choice(OTHER_COMPANIES)
    elif kind == "person":
        value = rng.choice(PEOPLE)
    elif kind == "typo":
        value = _swap_two(legal, rng)
    elif kind == "legal_form":
        value = legal.split(" Pvt")[0].split(" Ltd")[0].split(" GmbH")[0].split(" LLC")[0] + rng.choice([" LLP", " Inc", " Limited"])
    elif kind == "plain":
        value = legal.replace(" Pvt. Ltd.", "").replace(" Private Limited", "").replace(" Ltd", "").replace(" GmbH", "").replace(" LLC", "")
    else:
        value = legal.upper().replace("PVT. LTD.", "PRIVATE LIMITED")
    _put(form, "bank.account_holder", value)


def free_mail(form, rng):
    name = (_get(form, "contact.name") or "accounts").lower().replace(" ", ".")
    _put(form, "contact.email", f"{name}@{rng.choice(FREE_DOMAINS)}")


def broken_email(form, rng):
    email = _get(form, "contact.email") or "accounts@vendor.example"
    _put(form, "contact.email", email.replace("@", rng.choice(["", " at ", "#"])))


def remove_document(form, rng):
    if form["documents"]:
        form["documents"].remove(rng.choice(form["documents"]))


def clear_documents(form, rng):
    form["documents"] = []


def add_document(form, rng):
    for doc in ("insurance_certificate", "incorporation_certificate", "tax_certificate", "bank_letter"):
        if doc not in form["documents"] and rng.random() < 0.6:
            form["documents"].append(doc)
            form["documents"].sort()
            return


def change_entity_type(form, rng):
    _put(form, "company.entity_type", rng.choice([e for e in steps.ENTITY_TYPES if e != _get(form, "company.entity_type")]))


def change_category(form, rng):
    _put(form, "category", rng.choice(steps.CATEGORIES))


def raise_spend(form, rng):
    _put(form, "annual_spend_usd", rng.choice([20_000, 90_000, 260_000, 400_000, 750_000]))


def change_state(form, rng):
    _put(form, "company.address.state", rng.choice(STATES))


def reformat_ids(form, rng):
    """Harmless re-typing: spaces, dashes, lower case. The checks clean these, so it is no problem."""
    for path in _present(form, ["tax.tax_id", "bank.iban", "bank.ifsc", "tax.pan"]):
        value = ids._clean(_get(form, path))
        style = rng.choice(["lower", "spaced", "plain"])
        if style == "lower":
            value = value.lower()
        elif style == "spaced":
            value = " ".join(value[i:i + 4] for i in range(0, len(value), 4))
        _put(form, path, value)


def retype_text(form, rng):
    """Harmless: extra spaces around text, a different trade name or website."""
    for path in _present(form, ["company.legal_name", "contact.name", "company.address.line1"]):
        _put(form, path, f"  {_get(form, path)} ")
    _put(form, "company.trade_name", rng.choice([None, "Vendor Trading"]))


def swap_pan(form, rng):
    if _get(form, "company.country") != "IN":
        return
    _put(form, "tax.pan", rng.choice(["AAPCB4821K", "AAMCS2290H", "BQKPI5512M", rng.choice(["XYZ12", "AAPCB48K", "1234567890"])]))


def _drop_from(step_name):
    def drop(form, rng):
        from app import checks

        own = [p for p in steps.FIELDS[step_name] if p != "documents"]
        paths = _present(form, [p for p in own if p in checks.required_fields(form)] if rng.random() < 0.75 else own)
        if paths:
            _put(form, rng.choice(paths), None)
    drop.__name__ = f"drop_{step_name}_field"
    return drop


drop_company_field, drop_bank_field, drop_contact_field = (_drop_from(s) for s in ("company", "bank", "contact"))


def drop_tax_id(form, rng):
    _put(form, "tax.tax_id", None)


# (function, weight). The weights keep every step near a 30-60% problem rate.
PERTURBATIONS = [
    (drop_field, 4), (drop_required_field, 3), (swap_digits, 4), (wrong_check_digit, 4), (bank_number_slip, 3),
    (iban_from_another_country, 2), (holder_changed, 8), (free_mail, 5), (broken_email, 1.5), (remove_document, 10),
    (clear_documents, 2), (add_document, 2), (other_number_in_gstin_box, 4), (change_country, 3),
    (change_entity_type, 4), (change_category, 2), (raise_spend, 3),
    (change_state, 3), (reformat_ids, 3), (retype_text, 2), (swap_pan, 2), (drop_tax_id, 1),
    (drop_company_field, 13), (drop_bank_field, 4), (drop_contact_field, 6),
]
CHANGES_PER_FORM = [(1, 2), (2, 3), (3, 3), (4, 2), (5, 1)]


def _weighted(rng: random.Random, options):
    return rng.choices([o for o, _ in options], weights=[w for _, w in options])[0]


def spotter_rows(seed: int, n: int, bases: tuple[str, ...] | None = None) -> list[tuple[dict, dict]]:
    """n (form, labels) pairs made from the named base samples (all 9 when none are named). The same seed and
    bases always give the same rows."""
    rng = random.Random(seed)
    bases = base_forms(bases)
    rows = []
    for _ in range(n):
        form = copy.deepcopy(rng.choice(bases))
        for _ in range(_weighted(rng, CHANGES_PER_FORM)):
            _weighted(rng, PERTURBATIONS)(form, rng)
        rows.append((form, steps.step_problems(form)))
    return rows


if __name__ == "__main__":
    data = spotter_rows(11, 4000, TRAIN_BASES)
    for step in steps.STEPS:
        print(step, round(sum(labels[step] for _, labels in data) / len(data), 3))
