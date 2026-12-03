"""Country-aware onboarding (ADR-0011): one table (app/countries.py) decides each country's tax ID, bank fields
and documents; the rules, the submission model and the forms all follow it."""

import copy
import datetime
import json
from pathlib import Path

import pytest

from app import checks, countries, db, ids
from app.pet import guard
from app.schema import Submission

FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "src"

# A well-formed vendor of each country (made-up numbers with valid check digits).
SUBS = {
    "IN": {"company": {"legal_name": "Brightline Logistics Pvt. Ltd.", "entity_type": "company", "country": "IN",
                       "address": {"line1": "Unit 14", "city": "Thane", "state": "Maharashtra", "postal_code": "421302"}},
           "tax": {"tax_id": "27AAPCB4821K1ZC", "pan": "AAPCB4821K"},
           "bank": {"account_holder": "Brightline Logistics Pvt. Ltd.", "account_number": "50200041873365",
                    "ifsc": "SFHB0000123"}},
    "US": {"company": {"legal_name": "Apex Office Supplies LLC", "entity_type": "company", "country": "US",
                       "address": {"line1": "1180 W Fulton Market", "city": "Chicago", "postal_code": "60607"}},
           "tax": {"tax_id": "84-2715093"},
           "bank": {"account_holder": "Apex Office Supplies LLC", "account_number": "4471902266",
                    "routing_number": "071999124"}},
    "GB": {"company": {"legal_name": "Kestrel Facility Services Ltd", "entity_type": "company", "country": "GB",
                       "registration_number": "10942271",
                       "address": {"line1": "3 Ancoats Works", "city": "Manchester", "postal_code": "M4 7DS"}},
           "tax": {"tax_id": "GB284917518"},
           "bank": {"account_holder": "Kestrel Facility Services Ltd", "account_number": "71625093",
                    "sort_code": "99-21-47"}},
    "DE": {"company": {"legal_name": "Nordwerk Software GmbH", "entity_type": "company", "country": "DE",
                       "address": {"line1": "Stresemannstraße 29", "city": "Hamburg", "postal_code": "22769"}},
           "tax": {"tax_id": "DE814620937"},
           "bank": {"account_holder": "Nordwerk Software GmbH", "iban": "DE89 3704 0044 0532 0130 00",
                    "swift": "COBADEFFXXX"}},
}
for _sub in SUBS.values():
    _sub.update({"contact": {"name": "A Person", "email": "accounts@vendor.example"}, "category": "software"})


def ctx(sub):
    return checks.Ctx(sub=copy.deepcopy(sub), docs={}, conn=db.conn(), today=datetime.date(2026, 11, 29))


def failing(items):
    return {c["id"]: c for c in items if c["result"] in ("failed", "review")}


@pytest.mark.parametrize("country", countries.CODES)
def test_each_countrys_happy_form_passes_completeness_and_formats(country):
    c = ctx(SUBS[country])
    assert failing(checks.check_formats(c)) == {}
    rows = {r["id"]: r for r in checks.check_completeness(c)}
    assert rows["required_fields"]["result"] == "passed"
    passed = {r["id"] for r in checks.check_formats(c) if r["result"] == "passed"}
    assert "tax_id_format" in passed
    assert {f"bank_format:{f.key}" for f in countries.COUNTRIES[country].bank
            if f.validator and SUBS[country]["bank"].get(f.key)} <= passed
    Submission.model_validate(SUBS[country])  # the model takes it


@pytest.mark.parametrize("country, missing", [
    ("IN", ["tax.pan", "bank.ifsc"]), ("US", ["bank.routing_number"]), ("GB", ["bank.sort_code"]), ("DE", ["bank.iban"]),
])
def test_each_country_asks_for_its_own_fields(country, missing):
    sub = copy.deepcopy(SUBS[country])
    for path in missing:
        section, key = path.split(".")
        del sub[section][key]
    row = {r["id"]: r for r in checks.check_completeness(ctx(sub))}["required_fields"]
    assert row["evidence"]["missing"] == missing


def test_a_uk_vendor_may_give_an_iban_instead_of_account_and_sort_code():
    sub = copy.deepcopy(SUBS["GB"])
    sub["bank"] = {"account_holder": sub["bank"]["account_holder"], "iban": "GB29 NWBK 6016 1331 9268 19"}
    assert {r["id"]: r for r in checks.check_completeness(ctx(sub))}["required_fields"]["result"] == "passed"


@pytest.mark.parametrize("country, label", [("IN", "GSTIN"), ("US", "EIN"), ("GB", "UK VAT number"),
                                            ("DE", "German VAT ID (USt-IdNr.)")])
def test_the_tax_id_is_named_and_checked_as_the_countrys(country, label):
    sub = copy.deepcopy(SUBS[country])
    sub["tax"]["tax_id"] = "BADTAX"
    row = failing(checks.check_formats(ctx(sub)))["tax_id_format"]
    assert row["title"].startswith(label) and label in row["request"]
    del sub["tax"]["tax_id"]
    assert label in {r["id"]: r for r in checks.check_completeness(ctx(sub))}["required_fields"]["request"]


def test_another_countrys_tax_id_is_recognised_and_explained():
    sub = copy.deepcopy(SUBS["DE"])
    sub["tax"]["tax_id"] = "GB284917518"
    row = failing(checks.check_formats(ctx(sub)))["tax_id_format"]
    assert row["evidence"]["detected_country"] == "GB"
    assert "United Kingdom number" in row["request"] and "registered in Germany" in row["request"]
    assert "correct your country" not in row["request"]  # the correction form has no country field


@pytest.mark.parametrize("country, bad", [
    ("IN", {"iban": "DE89370400440532013000"}), ("IN", {"sort_code": "20-00-00"}), ("US", {"ifsc": "SFHB0000123"}),
    ("GB", {"routing_number": "071999124"}), ("DE", {"account_number": "12345678"}), ("DE", {"ifsc": "SFHB0000123"}),
    ("US", {"iban": "DE89370400440532013000"}),
])
def test_a_field_of_another_country_is_refused_with_a_plain_message(staff, country, bad):
    sub = copy.deepcopy(SUBS[country])
    sub["bank"].update(bad)
    sent = staff.post("/api/runs", data={"submission": json.dumps(sub)})
    assert sent.status_code == 422, sent.text
    msg = sent.json()["detail"][0]["msg"]
    assert f"registered in {countries.COUNTRIES[country].name_in_text}" in msg
    assert db.conn().execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


def test_a_pan_is_india_only(staff):
    sub = copy.deepcopy(SUBS["US"])
    sub["tax"]["pan"] = "AAPCB4821K"
    sent = staff.post("/api/runs", data={"submission": json.dumps(sub)})
    assert sent.status_code == 422 and "A PAN is not used" in sent.json()["detail"][0]["msg"]


@pytest.mark.parametrize("country", countries.CODES)
def test_each_countrys_happy_form_is_taken(staff, country):
    sent = staff.post("/api/runs", data={"submission": json.dumps(SUBS[country])})
    assert sent.status_code == 200, sent.text


@pytest.fixture
def staff():
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)


# ---------------------------------------------------------------- documents

@pytest.mark.parametrize("country, entity, expected", [
    ("IN", "company", ["tax_certificate", "incorporation_certificate", "bank_letter"]),
    ("IN", "partnership", ["tax_certificate", "bank_letter"]),
    ("US", "llp", ["tax_certificate", "incorporation_certificate", "bank_letter"]),
    ("GB", "sole_proprietor", ["tax_certificate", "bank_letter"]),
    ("DE", "partnership", ["tax_certificate", "incorporation_certificate", "bank_letter"]),  # in the Handelsregister
    ("DE", "sole_proprietor", ["tax_certificate", "bank_letter"]),
])
def test_each_country_has_its_own_required_documents(country, entity, expected):
    sub = copy.deepcopy(SUBS[country])
    sub["company"]["entity_type"] = entity
    assert checks.required_documents(sub) == expected
    sub["category"] = "logistics"
    assert checks.required_documents(sub) == expected + ["insurance_certificate"]


@pytest.mark.parametrize("country, label", [
    ("IN", "GST registration certificate"), ("US", "Form W-9 or IRS EIN letter"),
    ("GB", "VAT registration certificate"), ("DE", "VAT ID confirmation letter"),
])
def test_the_missing_document_is_asked_for_by_the_countrys_name(country, label):
    row = {r["id"]: r for r in checks.check_completeness(ctx(SUBS[country]))}["doc_present:tax_certificate"]
    assert row["title"] == f"{label} attached" and label in row["request"]


def test_every_country_uses_the_four_known_document_kinds():
    from app.schema import DOC_LABELS

    for country in countries.COUNTRIES.values():
        assert [d.key for d in country.documents] == list(DOC_LABELS)


def test_a_document_slot_outside_the_countrys_list_is_refused(monkeypatch):
    from fastapi import HTTPException

    from app import intake

    monkeypatch.setattr(countries, "doc_types", lambda code: ("tax_certificate", "bank_letter"))
    sub = Submission.model_validate(SUBS["US"])
    intake.check_slots(sub, {"tax_certificate": ("a.pdf", b"%PDF")})
    with pytest.raises(HTTPException) as refused:
        intake.check_slots(sub, {"insurance_certificate": ("a.pdf", b"%PDF")})
    assert refused.value.status_code == 422 and "the United States" in refused.value.detail


# ---------------------------------------------------------------- the frontend mirror and the words

def test_the_frontend_has_the_same_table():
    """frontend/src/countries.json is written by `python -m scripts.export_countries`."""
    mirror = json.loads((FRONTEND / "countries.json").read_text(encoding="utf-8"))
    assert mirror == countries.export()


def test_no_vendor_facing_country_text_uses_a_banned_word():
    words = []
    for country in countries.COUNTRIES.values():
        words += [country.name, country.name_in_text]
        for f in country.company + country.tax + country.bank:
            words += [f.label, f.hint, f.example]
        for d in country.documents:
            words += [d.label, d.hint]
        words += countries.foreign_fields(country.code, {"bank": {k: "x" for k in countries.ALL_BANK_KEYS},
                                                         "tax": {"pan": "x"}})
    for text in words:
        assert not guard.BANNED.search(text or ""), text


def test_a_validator_name_exists_for_every_field():
    for f in (f for c in countries.COUNTRIES.values() for f in countries.fields(c.code)):
        assert f.validator is None or f.validator in countries.VALIDATORS
    assert ids.validate_account_number("4471", "US")[1] is None
