"""Single rules, on hand-built submissions (no PDFs needed)."""

import copy
import datetime

import pytest

from app import checks, db, decide

BASE = {
    "company": {"legal_name": "Brightline Logistics Pvt. Ltd.", "trade_name": "Brightline Logistics",
                "entity_type": "company", "country": "IN",
                "address": {"line1": "Unit 14", "city": "Thane", "state": "Maharashtra", "postal_code": "421302"}},
    "tax": {"tax_id": "27AAPCB4821K1ZC", "pan": "AAPCB4821K"},
    "bank": {"account_holder": "Brightline Logistics Private Limited", "account_number": "50200041873365",
             "ifsc": "SFHB0000123"},
    "contact": {"name": "Priya", "email": "accounts@brightline.example"},
    "category": "goods",
}


def ctx(sub=None, docs=None):
    return checks.Ctx(sub=sub or copy.deepcopy(BASE), docs=docs or {}, conn=db.conn(),
                      today=datetime.date(2026, 11, 29))


def doc(doc_type, **fields):
    return {"id": "x", "filename": f"{doc_type}.pdf",
            "extraction": {"detected_type": doc_type, "fields": fields, "method": "test", "readable": True}}


def by_id(items):
    return {c["id"]: c for c in items}


def test_empty_submission_lists_what_is_missing_without_crashing():
    c = checks.Ctx(sub={}, docs={}, conn=db.conn())
    items = (checks.check_completeness(c) + checks.check_documents(c) + checks.check_formats(c)
             + checks.check_cross(c) + checks.check_risk(c))
    decision = decide.decide(items)
    assert decision["status"] == "pending" and decision["pending_kind"] == "vendor_action"
    assert "Legal company name" in decision["requests"][0]
    assert any("tax registration certificate" in r for r in decision["requests"])


def test_india_needs_pan_and_ifsc():
    sub = copy.deepcopy(BASE)
    del sub["tax"]["pan"], sub["bank"]["ifsc"]
    missing = by_id(checks.check_completeness(ctx(sub)))["required_fields"]["evidence"]["missing"]
    assert missing == ["tax.pan", "bank.ifsc"]


def test_insurance_required_for_logistics_or_big_spend():
    assert "insurance_certificate" not in checks.required_documents(BASE)
    assert "insurance_certificate" in checks.required_documents({**BASE, "category": "logistics"})
    assert "insurance_certificate" in checks.required_documents({**BASE, "annual_spend_usd": 300000})
    sole = {**BASE, "company": {**BASE["company"], "entity_type": "sole_proprietor"}}
    assert "incorporation_certificate" not in checks.required_documents(sole)


def test_gstin_typo_gets_a_specific_message():
    sub = copy.deepcopy(BASE)
    sub["tax"]["tax_id"] = "27AAPCB4821K1ZD"
    item = by_id(checks.check_formats(ctx(sub)))["tax_id_format"]
    assert item["result"] == "failed" and "typing mistake" in item["request"]


def test_pan_of_an_individual_for_a_company_goes_to_review():
    sub = copy.deepcopy(BASE)
    sub["tax"]["pan"] = "AAPPB4821K"
    assert by_id(checks.check_formats(ctx(sub)))["pan_format"]["result"] == "review"


def test_gstin_state_must_match_address_state():
    sub = copy.deepcopy(BASE)
    sub["company"]["address"]["state"] = "Karnataka"
    item = by_id(checks.check_cross(ctx(sub)))["gst_state"]
    assert item["result"] == "failed" and "Maharashtra" in item["request"]


def test_bank_letter_with_different_account_number_needs_a_callback():
    c = ctx(docs={"bank_letter": doc("bank_letter", account_holder="Brightline Logistics Private Limited",
                                     account_number="50200041873399", ifsc="SFHB0000123")})
    item = by_id(checks.check_cross(c))["bank_letter_details"]
    assert item["result"] == "review" and "independent source" in item["reason"]


def test_sole_proprietor_may_be_paid_into_own_name():
    sub = copy.deepcopy(BASE)
    sub["company"].update(legal_name="Lotus Print Works", entity_type="sole_proprietor", trade_name=None)
    sub["bank"]["account_holder"] = "Meera Iyer"
    sub["contact"]["name"] = "Meera Iyer"
    assert by_id(checks.check_cross(ctx(sub)))["holder:form"]["result"] == "passed"
    sub["contact"]["name"] = "Someone Else"
    assert by_id(checks.check_cross(ctx(sub)))["holder:form"]["result"] == "failed"


def test_there_is_no_bank_country_rule_any_more():
    """The old "bank account abroad" row read a typed bank_country; that field is gone (the bank country now
    comes from an IBAN, ADR-0011), so a stray bank_country on an Indian form makes no row."""
    sub = copy.deepcopy(BASE)
    sub["bank"]["bank_country"] = "AE"
    assert "bank_country" not in by_id(checks.check_cross(ctx(sub)))


def test_sanctions_match_rejects_and_vendor_is_not_told_why():
    sub = copy.deepcopy(BASE)
    sub["company"]["legal_name"] = "Volkov Maritime Trading L.L.C."
    items = checks.check_risk(ctx(sub))
    assert by_id(items)["sanctions:vendor"]["severity"] == "blocker"
    decision = decide.decide(items)
    message = decide.vendor_message(decision, sub, "R-1", None)
    assert decision["status"] == "rejected"
    assert "sanction" not in message["body"].lower() and "watch" not in message["body"].lower()


def test_cancelled_tax_registration_is_a_blocker():
    sub = copy.deepcopy(BASE)
    cancelled = next(r for r in __import__("app.registry", fromlist=["x"]).tax_registry().values()
                     if r["status"] == "Cancelled")
    sub["company"]["legal_name"] = cancelled["legal_name"]
    sub["tax"]["tax_id"] = cancelled["tax_id"]
    item = by_id(checks.check_risk(ctx(sub)))["tax_registry"]
    assert item["severity"] == "blocker" and "CANCELLED" in item["reason"]


def test_expired_insurance_and_old_bank_letter_are_fixable():
    c = ctx(docs={"insurance_certificate": doc("insurance_certificate", insured_name="Brightline Logistics Ltd",
                                               expiry_date="2026-08-31"),
                  "bank_letter": doc("bank_letter", letter_date="2025-06-01")})
    items = by_id(checks.check_risk(c))
    assert items["insurance_expiry"]["severity"] == "fixable"
    assert items["bank_letter_date"]["severity"] == "fixable"


def test_new_company_with_big_contract_goes_to_review():
    sub = {**copy.deepcopy(BASE), "annual_spend_usd": 150000}
    c = ctx(sub, docs={"incorporation_certificate": doc("incorporation_certificate", incorporation_date="2026-09-01")})
    assert by_id(checks.check_risk(c))["company_age"]["result"] == "review"


def test_decision_priority_blocker_then_fixable_then_review():
    rows = [{"id": "a", "title": "a", "result": "review", "severity": "review", "reason": "r", "request": None},
            {"id": "b", "title": "b", "result": "failed", "severity": "fixable", "reason": "f", "request": "send x"}]
    assert decide.decide(rows)["pending_kind"] == "vendor_action"
    assert decide.decide(rows[:1])["pending_kind"] == "internal_review"
    rows.append({"id": "c", "title": "c", "result": "failed", "severity": "blocker", "reason": "stop", "request": None})
    assert decide.decide(rows)["status"] == "rejected"
    assert decide.decide([])["status"] == "approved"


# ---------------------------------------------------------------- vendor messages point somewhere real

def _decision(status, kind=None, blockers=(), requests=()):
    return {"status": status, "pending_kind": kind, "blockers": [{"id": b} for b in blockers],
            "requests": list(requests)}


SUB = {"contact": {"name": "Asha", "email": "asha@example.test"}, "company": {"legal_name": "Asha Supplies Ltd"}}


def test_vendor_messages_never_ask_for_an_email_reply(monkeypatch):
    for decision in (_decision("rejected", blockers=["sanctions:vendor"]),
                     _decision("rejected", blockers=["duplicate_vendor"]),
                     _decision("pending", "vendor_action", requests=["Send a bank letter."]),
                     _decision("pending", "internal_review"), _decision("approved")):
        body = decide.vendor_message(decision, SUB, "R-1", "V-1")["body"]
        assert "reply" not in body.lower(), body


def test_rejection_names_the_procurement_contact_but_not_the_reason(monkeypatch):
    body = decide.vendor_message(_decision("rejected", blockers=["sanctions:vendor"]), SUB, "R-1", None)["body"]
    assert "procurement@example.test" in body
    assert "sanction" not in body.lower() and "watch" not in body.lower()
    monkeypatch.setenv("VO_PROCUREMENT_CONTACT", "buying@example.test")
    duplicate = decide.vendor_message(_decision("rejected", blockers=["duplicate_vendor"]), SUB, "R-1", None)["body"]
    assert "buying@example.test" in duplicate
    # A duplicate gets exactly the words any other rejection gets: nothing says the details are known.
    sanctioned = decide.vendor_message(_decision("rejected", blockers=["sanctions:vendor"]), SUB, "R-1", None)["body"]
    assert duplicate == sanctioned and "on file" not in duplicate and "match" not in duplicate


@pytest.mark.parametrize("status,kind", [("rejected", None), ("pending", "vendor_action"),
                                         ("pending", "internal_review"), ("approved", None)])
def test_a_name_ending_in_a_full_stop_gets_one_full_stop(status, kind):
    sub = {**SUB, "company": {"legal_name": "Asha Supplies Ltd."}}
    body = decide.vendor_message(_decision(status, kind, requests=["Send a bank letter."]), sub, "R-1", "V-1")["body"]
    assert "Ltd.." not in body and "Asha Supplies Ltd" in body


def test_correction_link_is_the_portal_page_of_the_run(monkeypatch):
    message = decide.vendor_message(_decision("pending", "vendor_action", requests=["Send a bank letter."]),
                                    SUB, "R-ABC", None)
    assert "http://localhost:8000/portal/runs/R-ABC" in message["body"]
    monkeypatch.setenv("VO_PUBLIC_URL", "https://vendors.example.test/")
    message = decide.vendor_message(_decision("pending", "vendor_action", requests=["Send a bank letter."]),
                                    SUB, "R-ABC", None)
    assert "https://vendors.example.test/portal/runs/R-ABC" in message["body"]
    assert "vendors.example.com" not in message["body"]


# ------------------------------------------------------------------ the contact phone (BQ)

def _phone_rows(phone):
    sub = copy.deepcopy(BASE)
    sub["contact"]["phone"] = phone
    return [c for c in checks.check_formats(ctx(sub)) if c["id"] == "phone"]


def test_a_phone_that_is_not_a_phone_gets_a_fixable_row_that_does_not_echo_it():
    for bad in ("call me maybe", "12345", "<script>alert(1)</script>", "+91 (98200) abc 11223"):
        [row] = _phone_rows(bad)
        assert row["result"] == "failed" and row["severity"] == "fixable"
        assert "phone" in row["request"].lower() and bad not in row["request"]


def test_good_phones_and_an_empty_phone_give_no_failed_row():
    for good in ("+91 98200 11223", "(040) 2286-1140", "+1.312.555.0148", "1234567", "+44 (0)20 7946 0958"):
        assert [r for r in _phone_rows(good) if r["result"] == "failed"] == []
    assert _phone_rows(None) == [] and _phone_rows("") == []


def test_the_phone_is_limited_to_40_characters_on_the_schema():
    import pytest
    from pydantic import ValidationError

    from app.schema import Contact

    Contact(phone="1" * 40)
    with pytest.raises(ValidationError):
        Contact(phone="1" * 41)
