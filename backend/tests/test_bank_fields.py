"""Step 2 bank fields (ADR-0010): the IFSC auto-fill route, the bank name against the IFSC directory's bank, and
the account-number length for banks whose lengths are known. Every new row is a review or a skip, never a blocker
and never a request to the vendor."""

import json

import pytest

from app import checks as rules
from app import db, ids, names, portal, verify
from app.verify import Verdict, base, fake
from tests.test_bank_changes import NEW_BANK, change_row, created
from tests.test_external_checks import run_sample
from tests.test_portal import BANNED

LEGAL = "Brightline Logistics Private Limited"


def ctx(bank: dict):
    return rules.Ctx(sub={"company": {"legal_name": LEGAL, "country": "IN"}, "bank": bank}, docs={}, conn=None)


def bank_name_row(bank: dict, verdict: Verdict, **kw):
    rows = rules.check_bank_name(ctx(bank), [verdict], **kw)
    assert len(rows) <= 1
    return rows[0] if rows else None


def confirmed(bank="HDFC Bank", branch="Example Branch", key="HDFC0CAGSBK"):
    return Verdict("ifsc", key, "confirmed", name=f"{bank} – {branch}",
                   detail={"bank": bank, "branch": branch, "city": "Mumbai", "state": "Maharashtra"})


# ---------------------------------------------------------------- matching bank names

@pytest.mark.parametrize("typed,bank", [
    ("HDFC Bank", "HDFC Bank"), ("hdfc bank ltd", "HDFC BANK"), ("HDFC Bank Limited", "HDFC Bank Ltd."),
    ("The Saffron Harbour Bank", "Saffron Harbour Bank"), ("Bank of Baroda", "BANK OF BARODA"),
    ("Western Ghats Co-operative Bank", "WESTERN GHATS COOPERATIVE BANK LIMITED"),
    ("Punjab & Sind Bank", "Punjab and Sind Bank"),
])
def test_the_same_bank_in_other_words_matches(typed, bank):
    assert names.same_bank(typed, bank)


@pytest.mark.parametrize("typed,bank", [
    ("State Bank of India", "Bank of India"), ("Indian Bank", "Bank of India"),
    ("Punjab National Bank", "Punjab & Sind Bank"), ("Central Bank of India", "Bank of India"),
    ("Bank of Baroda", "Baroda Bank"), ("SBI", "State Bank of India"), ("", "HDFC Bank"), ("HDFC Bank", None),
])
def test_different_banks_never_match(typed, bank):
    assert not names.same_bank(typed, bank)


# ---------------------------------------------------------------- the bank name rule

def test_a_matching_bank_name_passes(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = bank_name_row({"bank_name": "HDFC Bank Ltd", "ifsc": "HDFC0CAGSBK"}, confirmed())
    assert (row["id"], row["result"], row["severity"]) == ("bank_name:ifsc", "passed", "info")


def test_a_different_bank_name_is_a_review_never_a_request(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = bank_name_row({"bank_name": "Bank of India", "ifsc": "HDFC0CAGSBK"}, confirmed())
    assert (row["result"], row["severity"], row["request"]) == ("review", "review", None)
    assert "HDFC Bank" in row["reason"] and "Bank of India" in row["reason"]


def test_an_unknown_lookup_says_the_bank_could_not_be_confirmed(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = bank_name_row({"bank_name": "Saffron Harbour Bank"}, Verdict("ifsc", "SFHB0000456", "unknown"))
    assert (row["result"], row["severity"], row["request"]) == ("review", "review", None)
    assert row["reason"].startswith("We couldn't confirm the bank")
    assert bank_name_row({}, Verdict("ifsc", "SFHB0000456", "unknown"))["result"] == "review"


def test_not_found_no_bank_name_or_no_bank_from_the_directory_is_skipped(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    assert bank_name_row({"bank_name": "X Bank"}, Verdict("ifsc", "SFHB0001000", "not_found"))["result"] == "skipped"
    assert bank_name_row({}, confirmed())["result"] == "skipped"
    assert bank_name_row({"bank_name": "X Bank"}, Verdict("ifsc", "ABCD0123456", "confirmed"))["result"] == "skipped"


def test_no_row_when_checks_are_off_or_for_a_sample(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "off")
    assert bank_name_row({"bank_name": "Bank of India"}, confirmed()) is None
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    assert bank_name_row({"bank_name": "Bank of India"}, confirmed(), sample=True) is None
    assert rules.check_bank_name(ctx({"bank_name": "Bank of India"}), []) == []


def test_an_old_cached_verdict_without_detail_still_gives_the_bank(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    old = Verdict("ifsc", "HDFC0CAGSBK", "confirmed", name="HDFC Bank – Example Branch")
    assert bank_name_row({"bank_name": "HDFC Bank"}, old)["result"] == "passed"


def bank_rows(result):
    return {c["id"]: c for c in result["checks"] if c["id"] in ("bank_name:ifsc", "bank_format:account_length")}


def test_a_whole_run_with_the_right_bank_is_approved(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    result = run_sample("02_happy_india_scanned")
    assert bank_rows(result)["bank_name:ifsc"]["result"] == "passed"
    assert result["decision"]["status"] == "approved"


def test_a_whole_run_with_another_bank_goes_to_a_reviewer_not_the_vendor(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    result = run_sample("02_happy_india_scanned", {"bank.bank_name": "Banyan Grove Bank"})
    assert bank_rows(result)["bank_name:ifsc"]["result"] == "review"
    assert result["decision"]["status"] == "pending"
    assert result["decision"]["pending_kind"] == "internal_review"


def test_a_sample_run_has_no_bank_name_row(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    result = run_sample("02_happy_india_scanned", {"bank.bank_name": "Banyan Grove Bank"}, source="sample:{name}")
    assert "bank_name:ifsc" not in bank_rows(result)


# ---------------------------------------------------------------- account number length

def length_rows(bank):
    c = rules.Checks("formats")
    rules._check_bank_formats(c, {"bank": bank})
    return {r["id"]: r for r in c.items}


def test_the_table_is_empty_until_each_entry_has_a_source():
    # Every entry must name a public source from the bank, RBI or NPCI (see ids.py); none could be fetched.
    assert ids.BANK_ACCOUNT_LENGTHS == {}
    assert "bank_format:account_length" not in length_rows({"ifsc": "HDFC0CAGSBK", "account_number": "123456789"})


def test_a_known_bank_with_another_length_is_a_review(monkeypatch):
    monkeypatch.setattr(ids, "BANK_ACCOUNT_LENGTHS", {"SFHB": frozenset({14})})
    rows = length_rows({"ifsc": "SFHB0000456", "account_number": "123456789012"})
    row = rows["bank_format:account_length"]
    assert (row["result"], row["severity"], row["request"]) == ("review", "review", None)
    assert rows["bank_format:account_number"]["result"] == "passed"
    assert length_rows({"ifsc": "SFHB0000456", "account_number": "50200099887766"})[
        "bank_format:account_length"]["result"] == "passed"


def test_no_length_row_for_an_unknown_bank_or_a_bad_number(monkeypatch):
    monkeypatch.setattr(ids, "BANK_ACCOUNT_LENGTHS", {"SFHB": frozenset({14})})
    assert "bank_format:account_length" not in length_rows({"ifsc": "DKHB0004271", "account_number": "123456789012"})
    bad = length_rows({"ifsc": "SFHB0000456", "account_number": "12345678"})
    assert "bank_format:account_length" not in bad
    assert bad["bank_format:account_number"]["severity"] == "fixable"  # 9-18 digits stays a request
    assert "bank_format:account_length" not in length_rows({"ifsc": "SFHB000045", "account_number": "123456789012"})


# ---------------------------------------------------------------- the route

def test_a_vendor_gets_only_bank_branch_city_and_state(as_role, monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    response = as_role("vendor").get("/api/portal/ifsc/sfhb0000456")
    assert response.status_code == 200
    assert response.json() == {"status": "found", "bank": "Saffron Harbour Bank", "branch": "Example Branch",
                               "city": "Mumbai", "state": "Maharashtra"}


def test_not_found_and_unknown_have_plain_messages(as_role, monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    vendor = as_role("vendor")
    assert vendor.get("/api/portal/ifsc/SFHB0001000").json() == {
        "status": "not_found", "message": "We couldn't find this IFSC code. Check it and try again."}
    down = vendor.get("/api/portal/ifsc/DOWN0000001").json()
    assert down == {"status": "unknown", "message": portal.IFSC_UNKNOWN}
    assert "fake" not in json.dumps(down) and not BANNED.search(json.dumps(down))
    # a code the directory confirms without a bank name can't fill the form: the vendor types it
    assert vendor.get("/api/portal/ifsc/ABCD0123456").json()["status"] == "unknown"


def test_checks_off_answer_unknown(as_role, monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "off")
    assert as_role("vendor").get("/api/portal/ifsc/SFHB0000456").json()["status"] == "unknown"


@pytest.mark.parametrize("mode", ["live", "fake"])
@pytest.mark.parametrize("code", ["SFHB000045", "SFHB00004567", "SFHB1000456", "SFHB-000456", "SFHB0000%2F45",
                                  "..%2F..%2Fetc", "SFHB0000456%0A", "SFHB0000456%3Fx=1", "SFHB 000456",
                                  "SFHB0000456%23", "ＳFHB0000456", "SFHB000045६", "%20SFHB0000456"])
def test_a_bad_code_never_reaches_the_network(as_role, monkeypatch, mode, code):
    monkeypatch.setenv("VO_VERIFIERS", mode)
    monkeypatch.setattr(base, "new_client", lambda: (_ for _ in ()).throw(AssertionError("sent out")))
    monkeypatch.setattr(fake, "verdict", lambda *a: (_ for _ in ()).throw(AssertionError("looked up")))
    response = as_role("vendor").get(f"/api/portal/ifsc/{code}")
    assert response.status_code in (404, 422), response.text
    if response.status_code == 422:
        assert response.json()["detail"] == portal.IFSC_BAD


def test_a_good_code_in_live_mode_goes_out_once_and_is_cached(as_role, monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "live")
    sent = []

    def fetch(key, client):
        sent.append(key)
        return Verdict("ifsc", key, "confirmed", name="Saffron Harbour Bank – Thane West",
                       detail={"bank": "Saffron Harbour Bank", "branch": "Thane West", "city": "Thane", "state": "MH"})

    monkeypatch.setattr(verify.ifsc, "fetch", fetch)
    vendor = as_role("vendor")
    for _ in range(2):
        assert vendor.get("/api/portal/ifsc/SFHB0000456").json()["bank"] == "Saffron Harbour Bank"
    assert sent == ["SFHB0000456"]


def test_the_lookups_are_limited_per_hour(as_role, monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    monkeypatch.setattr(portal, "IFSC_PER_HOUR", 2)
    vendor = as_role("vendor")
    assert vendor.get("/api/portal/ifsc/SFHB0000456").status_code == 200
    assert vendor.get("/api/portal/ifsc/SFHB0000123").status_code == 200
    response = vendor.get("/api/portal/ifsc/SFHB0000456")
    assert response.status_code == 429 and response.json()["detail"] == portal.IFSC_LIMIT
    # a malformed code is refused before it counts
    assert vendor.get("/api/portal/ifsc/bad").status_code == 422


def test_the_lookups_in_flight_are_limited_per_user(as_role, monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    vendor = as_role("vendor")
    user_id = db.conn().execute("SELECT id FROM users WHERE email = 'vendor@example.test'").fetchone()[0]
    portal._ifsc_running[user_id] = portal.IFSC_AT_ONCE_PER_USER
    assert vendor.get("/api/portal/ifsc/SFHB0000456").status_code == 429
    portal._ifsc_running.pop(user_id)
    assert vendor.get("/api/portal/ifsc/SFHB0000456").status_code == 200
    assert user_id not in portal._ifsc_running  # the slot is given back


def test_staff_get_the_same_answer_on_their_own_route(as_role, monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    assert as_role("reviewer").get("/api/ifsc/SFHB0000456").json()["bank"] == "Saffron Harbour Bank"
    assert as_role("viewer").get("/api/ifsc/SFHB0000456").status_code == 403
    assert as_role("vendor").get("/api/ifsc/SFHB0000456").status_code == 403
    for role in ("viewer", "reviewer", "admin"):
        assert as_role(role).get("/api/portal/ifsc/SFHB0000456").status_code == 403


# ---------------------------------------------------------------- bank changes

def bank_change_rows(change_id):
    return {c["id"]: c for c in json.loads(change_row(change_id)["checks"])}


def test_a_bank_change_with_the_right_bank_passes_the_bank_name_row(as_role, monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    _, _, change_id = created(as_role)
    assert bank_change_rows(change_id)["bank_name:ifsc"]["result"] == "passed"
    assert change_row(change_id)["status"] == "awaiting_first"


def test_a_bank_change_with_another_bank_goes_to_a_person(as_role, monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    vendor, _, change_id = created(as_role, {**NEW_BANK, "bank_name": "Banyan Grove Bank"})
    rows = bank_change_rows(change_id)
    assert (rows["bank_name:ifsc"]["result"], rows["bank_name:ifsc"]["request"]) == ("review", None)
    assert change_row(change_id)["status"] == "awaiting_first"
    shown = json.dumps(vendor.get(f"/api/portal/bank-changes/{change_id}").json())
    assert "Banyan" not in shown and "IFSC directory" not in shown


def test_a_bank_change_whose_lookup_is_down_says_so_to_staff_only(as_role, monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    _, _, change_id = created(as_role, {**NEW_BANK, "ifsc": "DOWN0000456"})
    assert bank_change_rows(change_id)["bank_name:ifsc"]["result"] == "review"
    assert change_row(change_id)["status"] == "awaiting_first"


def test_a_bank_change_without_a_bank_name_still_works(as_role, monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    bank = {k: v for k, v in NEW_BANK.items() if k != "bank_name"}
    _, _, change_id = created(as_role, bank)
    assert bank_change_rows(change_id)["bank_name:ifsc"]["result"] == "skipped"
    assert change_row(change_id)["status"] == "awaiting_first"


def test_a_bank_change_with_a_length_the_bank_does_not_use_is_a_review(as_role, monkeypatch):
    monkeypatch.setattr(ids, "BANK_ACCOUNT_LENGTHS", {"SFHB": frozenset({14})})  # the approved record has 14
    _, _, change_id = created(as_role, {**NEW_BANK, "account_number": "502000998877"})
    row = bank_change_rows(change_id)["bank_format:account_length"]
    assert (row["result"], row["request"]) == ("review", None)
    assert change_row(change_id)["status"] == "awaiting_first"
