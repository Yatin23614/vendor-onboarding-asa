"""Bank-detail change requests: an approved vendor asks, two different staff members approve, and only then
are the new details used. A payment-fraud control, so the tests cover races, limits and what each side sees."""

import json
import threading

import pytest

from app import auth, db, files, pipeline, samples
from scripts.make_samples import cheque_letter
from tests.test_permissions import _settle
from tests.test_portal import BANNED, second_vendor, submit_and_wait

HOLDER = "BRIGHTLINE LOGISTICS PRIVATE LIMITED"
OLD_KEY = "IFSC:SFHB0000123:50200041873365"
NEW_BANK = {"account_holder": "Brightline Logistics Private Limited", "bank_name": "Saffron Harbour Bank",
            "account_number": "50200099887766", "ifsc": "SFHB0000456"}
NEW_KEY = "IFSC:SFHB0000456:50200099887766"
OLD_CONTACT = "accounts@brightline-logistics.example"  # the contact email on the approved sample run
OPEN_WORDS = {"Being checked", "We need something from you"}


def letter(bank: dict, date: str = "2026-10-01", holder: str = HOLDER) -> bytes:
    return cheque_letter(bank.get("bank_name") or "Saffron Harbour Bank", holder, bank.get("account_number") or "",
                         bank.get("ifsc") or "", date, "Thane West Branch")


def request_change(client, bank: dict | None = None, pdf: bytes | None = None):
    bank = NEW_BANK if bank is None else bank
    pdf = letter(bank) if pdf is None else pdf
    return client.post("/api/portal/bank-changes", data={"bank": json.dumps(bank)},
                       files={"bank_letter": ("new_bank_letter.pdf", pdf, "application/pdf")})


def approved_vendor(as_role):
    """The demo vendor, with an approved vendor record from the happy India sample."""
    vendor = as_role("vendor")
    run_id = submit_and_wait(vendor, "01_happy_india")
    row = db.conn().execute("SELECT id, bank_key FROM vendors WHERE run_id = ?", (run_id,)).fetchone()
    assert row is not None and row["bank_key"] == OLD_KEY
    return vendor, row["id"]


def change_row(change_id: str) -> dict:
    return dict(db.conn().execute("SELECT * FROM bank_changes WHERE id = ?", (change_id,)).fetchone())


def vendor_row(vendor_id: str) -> dict:
    return dict(db.conn().execute("SELECT * FROM vendors WHERE id = ?", (vendor_id,)).fetchone())


def staff_user(email: str, role: str = "reviewer"):
    """Another staff member, signed in for real."""
    from fastapi.testclient import TestClient

    from app.main import app

    auth.create_user(email, email.split("@")[0].title(), role, "a long enough password", actor="test")
    client = TestClient(app)
    response = client.post("/api/auth/login", json={"email": email, "password": "a long enough password"})
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = response.json()["csrf"]
    return client


def created(as_role, bank=None):
    vendor, vendor_id = approved_vendor(as_role)
    response = request_change(vendor, bank)
    assert response.status_code == 201, response.text
    return vendor, vendor_id, response.json()["id"]


APPROVE = {"called_vendor": True, "note": "Called the number on file; they confirmed the change."}


# ------------------------------------------------------------------ the two-person path

def test_happy_path_needs_two_people_and_then_changes_the_bank(as_role):
    vendor, vendor_id, change_id = created(as_role)
    assert change_row(change_id)["status"] == "awaiting_first"
    assert vendor.get("/api/portal/bank-changes").json() == [
        {"id": change_id, "status_word": "Being checked", "created_at": change_row(change_id)["created_at"]}]

    reviewer, admin = as_role("reviewer"), as_role("admin")
    first = reviewer.post(f"/api/bank-changes/{change_id}/approve", json=APPROVE)
    assert first.status_code == 200, first.text
    assert change_row(change_id)["status"] == "awaiting_second"
    assert change_row(change_id)["called_vendor"] == 1
    assert vendor_row(vendor_id)["bank_key"] == OLD_KEY  # one approval changes nothing

    second = admin.post(f"/api/bank-changes/{change_id}/confirm")
    assert second.status_code == 200, second.text
    row = change_row(change_id)
    assert row["status"] == "applied" and row["first_by"] != row["second_by"]
    record = vendor_row(vendor_id)
    assert record["bank_key"] == NEW_KEY
    assert json.loads(record["bank"])["account_number"] == NEW_BANK["account_number"]
    assert vendor.get("/api/portal/bank-changes").json()[0]["status_word"] == "Changed"

    # The owner hears about it on the address we already held: once when asked, once when applied.
    mail = db.conn().execute("SELECT to_addr, subject, body FROM outbox WHERE run_id = ? ORDER BY id",
                             (change_id,)).fetchall()
    assert [m["to_addr"] for m in mail] == [OLD_CONTACT, OLD_CONTACT]
    for m in mail:
        assert not BANNED.search(m["subject"] + m["body"])
        assert NEW_BANK["account_number"] not in m["body"]


def test_post_answers_received_and_the_list_has_only_safe_fields(as_role):
    vendor, _ = approved_vendor(as_role)
    response = request_change(vendor)
    assert response.status_code == 201
    assert set(response.json()) == {"id", "status_word"}
    assert response.json()["status_word"] == "Received"
    listed = vendor.get("/api/portal/bank-changes").json()
    assert [set(r) for r in listed] == [{"id", "status_word", "created_at"}]


def test_the_same_reviewer_cannot_confirm_their_own_approval(as_role):
    _, vendor_id, change_id = created(as_role)
    reviewer = as_role("reviewer")
    assert reviewer.post(f"/api/bank-changes/{change_id}/approve", json=APPROVE).status_code == 200
    again = reviewer.post(f"/api/bank-changes/{change_id}/confirm")
    assert again.status_code == 409
    assert again.json() == {"detail": "You approved this; another person must confirm it."}
    assert change_row(change_id)["status"] == "awaiting_second"
    assert vendor_row(vendor_id)["bank_key"] == OLD_KEY
    assert vendor_row(vendor_id)["bank"] is None


def test_confirm_before_approve_and_approve_twice_are_refused(as_role):
    _, vendor_id, change_id = created(as_role)
    reviewer, admin = as_role("reviewer"), as_role("admin")
    assert admin.post(f"/api/bank-changes/{change_id}/confirm").status_code == 409
    assert reviewer.post(f"/api/bank-changes/{change_id}/approve", json=APPROVE).status_code == 200
    assert admin.post(f"/api/bank-changes/{change_id}/approve", json=APPROVE).status_code == 409
    assert vendor_row(vendor_id)["bank_key"] == OLD_KEY
    assert reviewer.post("/api/bank-changes/BC-NOPE/approve", json=APPROVE).status_code == 404


def test_two_reviewers_confirming_at_once_apply_it_exactly_once(as_role):
    from app import bank_changes

    _, vendor_id, change_id = created(as_role)
    as_role("reviewer").post(f"/api/bank-changes/{change_id}/approve", json=APPROVE)
    first_by = change_row(change_id)["first_by"]
    racers = [auth.create_user(f"racer{i}@example.test", f"Racer {i}", "reviewer", "a long enough password",
                               actor="test") for i in (1, 2)]
    assert all(r["id"] != first_by for r in racers)
    start = threading.Barrier(2)
    outcomes: list = []

    def confirm(user):
        start.wait()
        try:
            bank_changes.confirm(change_id, user)
            outcomes.append("applied")
        except bank_changes.Conflict:
            outcomes.append("conflict")

    threads = [threading.Thread(target=confirm, args=(u,)) for u in racers]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(outcomes) == ["applied", "conflict"]
    assert change_row(change_id)["status"] == "applied"
    assert change_row(change_id)["second_by"] in {r["id"] for r in racers}
    assert vendor_row(vendor_id)["bank_key"] == NEW_KEY
    applied = db.conn().execute("SELECT COUNT(*) FROM audit WHERE run_id = ? AND action = 'bank_change_applied'",
                                (change_id,)).fetchone()[0]
    assert applied == 1
    sent = db.conn().execute("SELECT COUNT(*) FROM outbox WHERE run_id = ?", (change_id,)).fetchone()[0]
    assert sent == 2  # requested + applied, never a second "applied"


def test_approve_needs_called_vendor(as_role):
    _, _, change_id = created(as_role)
    reviewer = as_role("reviewer")
    for body in ({"note": "looks fine"}, {"called_vendor": False, "note": "looks fine"},
                 {"called_vendor": "yes", "note": "looks fine"}, {"called_vendor": 1, "note": "looks fine"},
                 {"called_vendor": "true", "note": "looks fine"}):
        response = reviewer.post(f"/api/bank-changes/{change_id}/approve", json=body)
        assert response.status_code == 422, response.text
    assert change_row(change_id)["status"] == "awaiting_first"


# ------------------------------------------------------------------ checks on the request

BAD_IFSC = "SFHB1000456"  # the 5th character of an IFSC is always 0


def test_a_malformed_ifsc_needs_the_vendor(as_role):
    _, _, change_id = created(as_role, {**NEW_BANK, "ifsc": BAD_IFSC})
    row = change_row(change_id)
    assert row["status"] == "needs_vendor"
    rows = {c["id"]: c for c in json.loads(row["checks"])}
    assert rows["bank_format:ifsc"]["result"] == "failed"
    assert rows["bank_format:ifsc"]["severity"] == "fixable"


def test_an_account_number_that_is_not_9_to_18_digits_needs_the_vendor(as_role):
    _, _, change_id = created(as_role, {**NEW_BANK, "account_number": "12345678"})
    rows = {c["id"]: c for c in json.loads(change_row(change_id)["checks"])}
    assert rows["bank_format:account_number"]["result"] == "failed"
    assert "9 to 18 digits" in rows["bank_format:account_number"]["request"]


def test_bank_fields_from_other_countries_are_refused_in_plain_words(as_role):
    """ADR-0011: an Indian vendor's new bank is an account number and IFSC; a UK sort code or an IBAN is a 422
    that names the field, and no request is made. A key no form has (bank_country) is still just dropped."""
    vendor, _ = approved_vendor(as_role)
    response = request_change(vendor, {**NEW_BANK, "iban": "GB82 TEST 1234 5698 7654 32", "sort_code": "20-00-00"})
    assert response.status_code == 422
    assert "A sort code is not used for a company registered in India" in response.json()["detail"]
    assert "An IBAN is not used" in response.json()["detail"]
    assert db.conn().execute("SELECT COUNT(*) FROM bank_changes").fetchone()[0] == 0
    kept = request_change(vendor, {**NEW_BANK, "bank_country": "GB"})
    assert kept.status_code == 201, kept.text
    assert set(json.loads(change_row(kept.json()["id"])["bank"])) == {"account_holder", "bank_name", "account_number", "ifsc"}


def test_ifsc_not_found_goes_to_a_person(as_role, monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    bank = {**NEW_BANK, "ifsc": "SFHB0001000"}  # the fake directory has no record of codes ending 000
    _, _, change_id = created(as_role, bank)
    row = change_row(change_id)
    assert row["status"] == "awaiting_first"
    rows = {c["id"]: c for c in json.loads(row["checks"])}
    assert rows["external:ifsc"]["result"] == "review"
    assert rows["external:ifsc"]["reason"] == "IFSC directory has no record of SFHB0001000."


def test_an_account_another_vendor_uses_is_blocked_and_not_open(as_role):
    master = db.conn().execute("SELECT bank_key FROM vendors WHERE id = 'V-1001'").fetchone()[0]
    _, code, account = master.split(":")
    bank = {**NEW_BANK, "ifsc": code, "account_number": account}
    vendor, vendor_id, change_id = created(as_role, bank)
    assert change_row(change_id)["status"] == "blocked"
    assert vendor.get("/api/portal/bank-changes").json()[0]["status_word"] == "Not changed"
    assert as_role("reviewer").post(f"/api/bank-changes/{change_id}/approve", json=APPROVE).status_code == 409
    assert vendor_row(vendor_id)["bank_key"] == OLD_KEY
    # a blocked request is closed, so it doesn't count as the one open request
    assert request_change(vendor).status_code == 201


def test_a_letter_with_different_details_goes_to_a_person(as_role):
    vendor, _ = approved_vendor(as_role)
    response = request_change(vendor, NEW_BANK, letter({**NEW_BANK, "account_number": "50200011112222"}))
    assert response.status_code == 201
    rows = {c["id"]: c for c in json.loads(change_row(response.json()["id"])["checks"])}
    assert rows["bank_letter_details"]["result"] == "review"


def test_an_old_letter_needs_the_vendor(as_role):
    vendor, _ = approved_vendor(as_role)
    response = request_change(vendor, NEW_BANK, letter(NEW_BANK, date="2025-01-02"))
    row = change_row(response.json()["id"])
    assert row["status"] == "needs_vendor"
    assert {c["id"]: c for c in json.loads(row["checks"])}["bank_letter_date"]["severity"] == "fixable"


def test_missing_bank_letter_or_bad_json_is_refused_before_anything_is_stored(as_role):
    vendor, _ = approved_vendor(as_role)
    assert vendor.post("/api/portal/bank-changes", data={"bank": json.dumps(NEW_BANK)}).status_code == 422
    assert request_change(vendor, pdf=b"not a pdf").status_code == 422
    response = vendor.post("/api/portal/bank-changes", data={"bank": "{not json"},
                           files={"bank_letter": ("x.pdf", letter(NEW_BANK), "application/pdf")})
    assert response.status_code == 422
    response = request_change(vendor, {**NEW_BANK, "account_number": "1" * 200})
    assert response.status_code == 422
    assert db.conn().execute("SELECT COUNT(*) FROM bank_changes").fetchone()[0] == 0


# ------------------------------------------------------------------ who may see what

def test_other_vendors_get_404(as_role):
    vendor, _, change_id = created(as_role)
    assert vendor.get(f"/api/portal/bank-changes/{change_id}").status_code == 200
    other = second_vendor()
    for response in (other.get(f"/api/portal/bank-changes/{change_id}"),
                     other.get("/api/portal/bank-changes/BC-NOPE")):
        assert response.status_code == 404
        assert response.json() == {"detail": "Not found"}
    assert other.get("/api/portal/bank-changes").json() == []
    # the other vendor has no approved record, so it cannot ask for a change either
    assert request_change(other).status_code == 404
    # and a vendor can never act on the staff routes
    assert other.post(f"/api/bank-changes/{change_id}/approve", json=APPROVE).status_code == 403
    assert vendor.post(f"/api/bank-changes/{change_id}/confirm").status_code == 403


def test_a_vendor_without_an_approved_record_gets_404(as_role):
    vendor = as_role("vendor")
    response = request_change(vendor)
    assert response.status_code == 404
    pending = submit_and_wait(vendor, "03_edge_personal_bank_account")  # waits on the vendor, not approved
    assert db.conn().execute("SELECT status FROM runs WHERE id = ?", (pending,)).fetchone()[0] == "pending"
    assert request_change(vendor).status_code == 404
    assert db.conn().execute("SELECT COUNT(*) FROM bank_changes").fetchone()[0] == 0


def test_bank_record_tells_the_portal_whether_and_which_country(as_role):
    vendor = as_role("vendor")
    assert vendor.get("/api/portal/bank-record").json() == {"approved": False}
    vendor, _ = approved_vendor(as_role)
    found = vendor.get("/api/portal/bank-record")
    assert found.status_code == 200
    assert set(found.json()) == {"approved", "legal_name", "country"}
    assert found.json()["approved"] is True and found.json()["country"] == "IN"
    assert "50200041873365" not in found.text


def test_a_record_approved_after_a_correction_is_found(as_role):
    vendor = as_role("vendor")
    asked = submit_and_wait(vendor, "09_edge_blurry_photo")
    patch, docs = samples.load_patch("09_edge_blurry_photo")
    again = vendor.post(f"/api/portal/runs/{asked}/resubmit", data={"submission": json.dumps(patch)},
                        files={k: (v[0], v[1], "application/pdf") for k, v in docs.items()})
    assert again.status_code == 201, again.text
    _settle()
    new_run = again.json()["run_id"]
    record = db.conn().execute("SELECT id FROM vendors WHERE run_id = ?", (new_run,)).fetchone()
    assert record is not None
    bank = {"account_holder": "Kaveri Fresh Foods Private Limited", "bank_name": "Banyan Grove Bank",
            "account_number": "6512700001111", "ifsc": "BNYG0008022"}
    response = request_change(vendor, bank, letter(bank, holder="KAVERI FRESH FOODS PRIVATE LIMITED"))
    assert response.status_code == 201, response.text
    assert change_row(response.json()["id"])["vendor_id"] == record["id"]


def test_staff_queue_masks_account_numbers(as_role):
    _, _, first = created(as_role, {**NEW_BANK, "ifsc": BAD_IFSC})
    as_role("reviewer").post(f"/api/bank-changes/{first}/reject", json={"note": "Wrong IFSC."})
    viewer = as_role("viewer")
    response = viewer.get("/api/bank-changes")
    assert response.status_code == 200
    text = response.text
    for secret in (NEW_BANK["account_number"], "50200041873365"):
        assert secret not in text, secret
    entry = response.json()[0]
    assert entry["bank"]["account_number"].endswith("7766")
    assert entry["old_bank"]["account_number"].endswith("3365")
    detail = viewer.get(f"/api/bank-changes/{first}")
    assert detail.status_code == 200
    assert NEW_BANK["account_number"] not in detail.text
    assert viewer.get(f"/api/bank-changes/{first}/letter").status_code == 403  # the letter shows it in full
    letter_pdf = as_role("reviewer").get(f"/api/bank-changes/{first}/letter")
    assert letter_pdf.status_code == 200 and letter_pdf.content.startswith(b"%PDF")


# ------------------------------------------------------------------ limits

def test_a_new_request_replaces_the_one_that_needs_the_vendor(as_role):
    from app.pet.guard import BANNED as PIP_BANNED

    vendor, _, old = created(as_role, {**NEW_BANK, "ifsc": BAD_IFSC})
    assert change_row(old)["status"] == "needs_vendor"
    listed = vendor.get("/api/portal/bank-changes").json()
    assert listed[0]["status_word"] == "We need something from you"
    assert any("IFSC" in line for line in listed[0]["requests"])
    detail = vendor.get(f"/api/portal/bank-changes/{old}")
    assert detail.json()["requests"] == listed[0]["requests"]
    assert not PIP_BANNED.search(detail.text) and not BANNED.search(detail.text)

    again = request_change(vendor)
    assert again.status_code == 201, again.text
    row = change_row(old)
    assert row["status"] == "rejected" and row["reject_note"] == "Replaced by a newer request from the vendor"
    assert change_row(again.json()["id"])["status"] == "awaiting_first"
    actions = [r[0] for r in db.conn().execute("SELECT action FROM audit WHERE run_id = ?", (old,)).fetchall()]
    assert "bank_change_replaced" in actions
    words = {r["id"]: r for r in vendor.get("/api/portal/bank-changes").json()}
    assert words[old]["status_word"] == "Not changed" and "requests" not in words[old]
    assert "requests" not in words[again.json()["id"]]


def test_the_vendor_sees_only_format_and_letter_requests(as_role):
    """A personal account holder is a fixable row too, but its text stays with staff: the vendor gets the
    general line instead, and nothing from the holder, sanctions or shared-account rows."""
    from app import bank_changes
    from app.pet.guard import BANNED as PIP_BANNED

    bank = {**NEW_BANK, "account_holder": "Ravi Kumar Sharma"}
    vendor, _ = approved_vendor(as_role)
    response = request_change(vendor, bank, letter(bank, holder="Ravi Kumar Sharma"))
    change_id = response.json()["id"]
    row = change_row(change_id)
    assert row["status"] == "needs_vendor", row["checks"]
    rows = {c["id"]: c for c in json.loads(row["checks"])}
    assert rows["holder:form"]["severity"] == "fixable"
    detail = vendor.get(f"/api/portal/bank-changes/{change_id}")
    assert detail.json()["requests"] == [bank_changes.FALLBACK_REQUEST]
    assert "Ravi" not in detail.text
    assert not PIP_BANNED.search(detail.text)


def test_one_open_request_at_a_time(as_role):
    vendor, _, change_id = created(as_role)
    again = request_change(vendor)
    assert again.status_code == 409
    assert again.json() == {"detail": "You already have a change in progress."}
    as_role("reviewer").post(f"/api/bank-changes/{change_id}/approve", json=APPROVE)
    assert request_change(vendor).status_code == 409  # awaiting_second is still open
    as_role("admin").post(f"/api/bank-changes/{change_id}/reject", json={"note": "Caller could not confirm."})
    assert request_change(vendor).status_code == 201


def test_three_requests_a_day(as_role):
    vendor, _ = approved_vendor(as_role)
    reviewer = as_role("reviewer")
    for _ in range(3):
        response = request_change(vendor)
        assert response.status_code == 201, response.text
        reviewer.post(f"/api/bank-changes/{response.json()['id']}/reject", json={"note": "Not confirmed."})
    fourth = request_change(vendor)
    assert fourth.status_code == 429
    assert "tomorrow" in fourth.json()["detail"]
    assert db.conn().execute("SELECT COUNT(*) FROM bank_changes").fetchone()[0] == 3


# ------------------------------------------------------------------ what the vendor is told

def test_a_rejection_never_tells_the_vendor_why(as_role):
    vendor, _, change_id = created(as_role)
    note = "Caller sounded unsure; the account looks like a mule account, possible fraud."
    response = as_role("reviewer").post(f"/api/bank-changes/{change_id}/reject", json={"note": note})
    assert response.status_code == 200
    assert change_row(change_id)["status"] == "rejected"
    detail = vendor.get(f"/api/portal/bank-changes/{change_id}")
    listed = vendor.get("/api/portal/bank-changes")
    assert detail.json()["status_word"] == "Not changed"
    assert "procurement@example.test" in detail.json()["status_line"]
    mail = db.conn().execute("SELECT subject, body FROM outbox WHERE run_id = ? ORDER BY id DESC",
                             (change_id,)).fetchone()
    for text in (detail.text, listed.text, mail["subject"] + mail["body"]):
        assert "mule" not in text and "unsure" not in text and not BANNED.search(text)
    assert "procurement@example.test" in mail["body"]
    # a rejected request can't be approved or confirmed afterwards
    assert as_role("admin").post(f"/api/bank-changes/{change_id}/approve", json=APPROVE).status_code == 409
    assert as_role("admin").post(f"/api/bank-changes/{change_id}/reject", json={"note": "again"}).status_code == 409


def test_old_details_stay_in_use_until_applied(as_role):
    vendor, vendor_id, change_id = created(as_role)
    before = vendor_row(vendor_id)
    as_role("reviewer").post(f"/api/bank-changes/{change_id}/approve", json=APPROVE)
    assert vendor_row(vendor_id) == before
    staff = as_role("viewer").get("/api/bank-changes").json()[0]
    assert staff["old_bank"]["ifsc"] == "SFHB0000123"
    assert staff["bank"]["ifsc"] == "SFHB0000456"


def test_audit_lines_are_added_never_updated(as_role):
    _, _, change_id = created(as_role)
    before = [tuple(r) for r in db.conn().execute("SELECT id, hash FROM audit ORDER BY id").fetchall()]
    as_role("reviewer").post(f"/api/bank-changes/{change_id}/approve", json=APPROVE)
    as_role("admin").post(f"/api/bank-changes/{change_id}/confirm")
    after = [tuple(r) for r in db.conn().execute("SELECT id, hash FROM audit ORDER BY id").fetchall()]
    assert after[:len(before)] == before
    actions = [r[0] for r in db.conn().execute("SELECT action FROM audit WHERE run_id = ? ORDER BY id",
                                               (change_id,)).fetchall()]
    assert actions[0] == "bank_change_requested"
    assert "bank_change_approved" in actions and "bank_change_applied" in actions
    assert db.verify_audit()["ok"]
    with pytest.raises(Exception):
        with db.transaction() as t:
            t.execute("UPDATE audit SET action = 'x' WHERE run_id = ?", (change_id,))


def test_no_store_on_portal_and_bank_change_answers(as_role):
    vendor, _, change_id = created(as_role)
    viewer = as_role("viewer")
    for response in (vendor.get("/api/portal/bank-changes"), vendor.get(f"/api/portal/bank-changes/{change_id}"),
                     vendor.get("/api/portal/runs"), viewer.get("/api/bank-changes"),
                     viewer.get(f"/api/bank-changes/{change_id}"), request_change(vendor)):
        assert response.headers["Cache-Control"] == "no-store", response.request.url


# ------------------------------------------------------------------ stored files

def test_the_letter_is_kept_and_counts_as_referenced(as_role):
    _, _, change_id = created(as_role)
    key = change_row(change_id)["document_key"]
    assert key and files.exists(key)
    assert pipeline._referenced(key)  # a failing onboarding request's cleanup must not delete it


def test_a_failed_request_leaves_no_file_behind(as_role, monkeypatch):
    from app import bank_changes

    vendor, _ = approved_vendor(as_role)
    pdf = letter({**NEW_BANK, "account_number": "50200033334444"})

    def broken(*_args, **_kwargs):
        raise RuntimeError("outbox is down")

    monkeypatch.setattr(bank_changes, "_queue_email", broken)
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app, raise_server_exceptions=False, cookies=vendor.cookies)
    client.headers.update(vendor.headers)
    response = request_change(client, {**NEW_BANK, "account_number": "50200033334444"}, pdf)
    assert response.status_code == 500
    assert db.conn().execute("SELECT COUNT(*) FROM bank_changes").fetchone()[0] == 0
    assert not files.exists(f"uploads/{files.sha256(pdf)}.pdf")


# ------------------------------------------------------------------ fix round 1

def test_confirm_after_it_was_applied_says_so(as_role):
    _, _, change_id = created(as_role)
    reviewer = as_role("reviewer")
    reviewer.post(f"/api/bank-changes/{change_id}/approve", json=APPROVE)
    assert as_role("admin").post(f"/api/bank-changes/{change_id}/confirm").status_code == 200
    late = reviewer.post(f"/api/bank-changes/{change_id}/confirm")
    assert late.status_code == 409
    assert late.json() == {"detail": "This request is no longer waiting for confirmation."}


def test_reject_keeps_the_approvers_note(as_role):
    _, _, change_id = created(as_role)
    reviewer = as_role("reviewer")
    reviewer.post(f"/api/bank-changes/{change_id}/approve", json=APPROVE)
    # the first approver may stop it later (Ruling BJ)
    response = reviewer.post(f"/api/bank-changes/{change_id}/reject", json={"note": "The letterhead looks wrong."})
    assert response.status_code == 200, response.text
    row = change_row(change_id)
    assert row["status"] == "rejected"
    assert row["note"] == APPROVE["note"] and row["reject_note"] == "The letterhead looks wrong."
    assert response.json()["note"] == APPROVE["note"]
    assert response.json()["reject_note"] == "The letterhead looks wrong."


def test_confirm_refuses_an_account_another_vendor_got_since(as_role):
    from app import registry

    _, vendor_id, change_id = created(as_role)
    as_role("reviewer").post(f"/api/bank-changes/{change_id}/approve", json=APPROVE)
    with db.transaction() as t:
        registry.add_vendor(t, "V-9901", "Example Unrelated Traders Ltd", "IN", "27AAACE0000A1Z5", NEW_KEY, None,
                            db.now())
    response = as_role("admin").post(f"/api/bank-changes/{change_id}/confirm")
    assert response.status_code == 409
    assert "another vendor" in response.json()["detail"]
    assert change_row(change_id)["status"] == "awaiting_second"
    assert vendor_row(vendor_id)["bank_key"] == OLD_KEY


def test_confirm_refuses_a_vendor_record_that_is_no_longer_active(as_role):
    _, vendor_id, change_id = created(as_role)
    as_role("reviewer").post(f"/api/bank-changes/{change_id}/approve", json=APPROVE)
    db.conn().execute("UPDATE vendors SET status = 'inactive' WHERE id = ?", (vendor_id,))
    response = as_role("admin").post(f"/api/bank-changes/{change_id}/confirm")
    assert response.status_code == 409
    assert "no longer active" in response.json()["detail"]
    assert change_row(change_id)["status"] == "awaiting_second"
    assert vendor_row(vendor_id)["bank_key"] == OLD_KEY


def test_only_the_one_open_index_counts_as_a_request_in_progress():
    from app import bank_changes

    def insert(change_id, status="awaiting_first"):
        db.conn().execute("INSERT INTO bank_changes (id, vendor_id, owner_user_id, bank, checks, status, created_at) "
                          "VALUES (?, 'V-1', 1, '{}', '[]', ?, ?)", (change_id, status, db.now()))

    insert("BC-A")
    with pytest.raises(Exception) as second_open:
        insert("BC-B")
    assert bank_changes._is_one_open_violation(second_open.value)
    with pytest.raises(Exception) as same_id:
        insert("BC-A", status="rejected")
    assert not bank_changes._is_one_open_violation(same_id.value)


def test_exact_account_numbers_are_masked_whatever_their_length():
    from app import bank_changes

    secrets = bank_changes.secrets_of({"account_number": "12345", "iban": "GB82 TEST 1234 5698 7654 32"})
    text = bank_changes.mask_text({"reason": "account 12345, IBAN GB82TEST12345698765432 and GB82 TEST 1234 5698 "
                                             "7654 32", "list": ["12345"]}, secrets)
    flat = json.dumps(text)
    assert "12345" not in flat.replace("•••• 2345", "") and "TEST" not in flat
    assert "2345" in flat and "5432" in flat


def test_staff_never_see_the_full_number_even_in_notes(as_role):
    _, _, change_id = created(as_role)
    note = f"Vendor read back {NEW_BANK['account_number']} on the phone."
    as_role("reviewer").post(f"/api/bank-changes/{change_id}/approve", json={"called_vendor": True, "note": note})
    detail = as_role("viewer").get(f"/api/bank-changes/{change_id}")
    assert NEW_BANK["account_number"] not in detail.text
    assert "7766" in detail.json()["note"]


def test_the_vendors_list_does_not_return_bank_json(as_role):
    _, vendor_id, change_id = created(as_role)
    as_role("reviewer").post(f"/api/bank-changes/{change_id}/approve", json=APPROVE)
    as_role("admin").post(f"/api/bank-changes/{change_id}/confirm")
    listed = as_role("viewer").get("/api/vendors")
    assert listed.status_code == 200
    mine = [v for v in listed.json() if v["id"] == vendor_id][0]
    assert "bank" not in mine
    assert NEW_BANK["account_number"] not in json.dumps({k: v for k, v in mine.items() if k != "bank_key"})


def test_a_fix_request_never_gives_the_vendor_a_full_account_number(as_role):
    bank = {**NEW_BANK, "account_number": "12345678"}  # too short for an Indian account: a fixable row quoting it
    vendor, _ = approved_vendor(as_role)
    response = request_change(vendor, bank, letter(bank))
    assert response.status_code == 201, response.text
    listed = vendor.get("/api/portal/bank-changes")
    detail = vendor.get(f"/api/portal/bank-changes/{response.json()['id']}")
    for answer in (listed, detail):
        assert "12345678" not in answer.text, answer.text
    assert detail.json()["status_word"] == "We need something from you", detail.json()
    assert any("•••• 5678" in line for line in detail.json()["requests"]), detail.json()


def test_the_same_account_with_a_new_letter_is_a_renewal_and_still_needs_two_people(as_role):
    """A letter more than a year old is renewed through the bank-change page with the account unchanged."""
    vendor, vendor_id = approved_vendor(as_role)
    old_bank = {"account_holder": "Brightline Logistics Private Limited", "bank_name": "Saffron Harbour Bank",
                "account_number": "50200041873365", "ifsc": "SFHB0000123"}
    response = request_change(vendor, old_bank)
    assert response.status_code == 201, response.text
    row = change_row(response.json()["id"])
    assert row["status"] == "awaiting_first"  # not blocked as "shared", not applied without two people
    first, second = staff_user("renew-a@example.test"), staff_user("renew-b@example.test")
    assert first.post(f"/api/bank-changes/{row['id']}/approve", json={"called_vendor": True, "note": "ok"}).status_code == 200
    assert second.post(f"/api/bank-changes/{row['id']}/confirm").status_code == 200
    assert change_row(row["id"])["status"] == "applied"
    assert vendor_row(vendor_id)["bank_key"] == OLD_KEY


# ------------------------------------------------------------------ the number on file (I2)

ON_FILE = {"contact_name": "Priya Kulkarni", "contact_phone": "+91 98200 11223", "contact_email": OLD_CONTACT}
PLANTED_PHONE = "+91 70000 00001"


def test_staff_see_the_contact_from_the_approved_run_not_the_request(as_role):
    vendor, vendor_id = approved_vendor(as_role)
    run_id = vendor_row(vendor_id)["run_id"]
    # A request that tries to carry its own phone number, in the bank JSON and as extra form fields.
    response = vendor.post("/api/portal/bank-changes",
                           data={"bank": json.dumps(NEW_BANK),
                                 "contact": json.dumps({"phone": PLANTED_PHONE, "name": "Someone Else"}),
                                 "contact_phone": PLANTED_PHONE},
                           files={"bank_letter": ("new_bank_letter.pdf", letter(NEW_BANK), "application/pdf")})
    assert response.status_code == 201, response.text
    change_id = response.json()["id"]
    detail = as_role("viewer").get(f"/api/bank-changes/{change_id}").json()
    assert {k: detail[k] for k in ON_FILE} == ON_FILE
    assert detail["run_id"] == run_id
    listed = [r for r in as_role("viewer").get("/api/bank-changes").json() if r["id"] == change_id][0]
    assert listed["contact_phone"] == ON_FILE["contact_phone"] and listed["run_id"] == run_id
    assert PLANTED_PHONE not in json.dumps(detail) and "Someone Else" not in json.dumps(detail)


def test_the_phone_on_file_comes_from_the_run_even_if_the_bank_json_has_one(as_role):
    vendor, _ = approved_vendor(as_role)
    response = request_change(vendor, {**NEW_BANK, "phone": PLANTED_PHONE})
    if response.status_code == 201:  # extra bank keys are dropped, never stored as a contact
        detail = as_role("viewer").get(f"/api/bank-changes/{response.json()['id']}").json()
        assert detail["contact_phone"] == ON_FILE["contact_phone"]
        assert PLANTED_PHONE not in json.dumps(detail)
    else:
        assert response.status_code == 422


def test_the_approve_audit_line_records_the_phone_on_file(as_role):
    _, _, change_id = created(as_role)
    assert as_role("reviewer").post(f"/api/bank-changes/{change_id}/approve", json=APPROVE).status_code == 200
    [line] = db.conn().execute("SELECT detail FROM audit WHERE run_id = ? AND action = 'bank_change_approved'",
                               (change_id,)).fetchall()
    assert json.loads(line["detail"])["phone_on_file"] == ON_FILE["contact_phone"]


# ------------------------------------------------------------------ the current bank on the vendor list (I3)

def test_the_vendors_list_shows_the_masked_current_bank_and_the_applied_change(as_role):
    _, vendor_id, change_id = created(as_role)
    viewer = as_role("viewer")
    before = [v for v in viewer.get("/api/vendors").json() if v["id"] == vendor_id][0]
    assert before["current_bank"]["account_number"] == "•••• 3365"
    assert before["bank_change_id"] is None and before["bank_changed_at"] is None
    as_role("reviewer").post(f"/api/bank-changes/{change_id}/approve", json=APPROVE)
    as_role("admin").post(f"/api/bank-changes/{change_id}/confirm")
    after = [v for v in viewer.get("/api/vendors").json() if v["id"] == vendor_id][0]
    assert after["current_bank"]["account_number"] == "•••• 7766"
    assert after["current_bank"]["ifsc"] == NEW_BANK["ifsc"]
    assert after["bank_change_id"] == change_id
    assert after["bank_changed_at"] == change_row(change_id)["second_at"]
    assert "bank" not in after
    assert NEW_BANK["account_number"] not in json.dumps(after["current_bank"])


def test_only_the_latest_applied_change_is_named(as_role):
    _, vendor_id, change_id = created(as_role)
    db.conn().execute("UPDATE bank_changes SET status = 'rejected' WHERE id = ?", (change_id,))
    row = [v for v in as_role("viewer").get("/api/vendors").json() if v["id"] == vendor_id][0]
    assert row["bank_change_id"] is None  # a rejected request changed nothing


def test_a_non_pdf_letter_is_refused_without_echoing_its_filename(as_role):
    vendor, _ = approved_vendor(as_role)
    response = vendor.post("/api/portal/bank-changes", data={"bank": json.dumps(NEW_BANK)},
                           files={"bank_letter": ("PLANTED-NAME-1234.png", b"\x89PNG....", "image/png")})
    assert response.status_code == 422
    assert "PLANTED-NAME" not in response.text
    assert response.json() == {"detail": "The bank letter or cancelled cheque is not a PDF."}


# ------------------------------------------------------------------ no approval without a number to call (BO)

NO_PHONE = "There is no phone number on file for this vendor. Enter the number you called and where it came from, or reject the request."
SOURCE = "The vendor's website contact page, checked by Priya on 3 March."


def _drop_phone_on_file(change_id: str) -> None:
    row = db.conn().execute("SELECT r.id, r.submission FROM bank_changes b JOIN vendors v ON v.id = b.vendor_id "
                            "JOIN runs r ON r.id = v.run_id WHERE b.id = ?", (change_id,)).fetchone()
    sub = json.loads(row["submission"])
    sub["contact"].pop("phone", None)
    db.conn().execute("UPDATE runs SET submission = ? WHERE id = ?", (json.dumps(sub), row["id"]))


def test_approval_is_refused_when_no_phone_is_on_file(as_role):
    _, _, change_id = created(as_role)
    _drop_phone_on_file(change_id)
    refused = as_role("reviewer").post(f"/api/bank-changes/{change_id}/approve", json=APPROVE)
    assert refused.status_code == 409
    assert refused.json() == {"detail": NO_PHONE}
    assert change_row(change_id)["status"] == "awaiting_first"


def test_approval_with_a_called_number_and_a_source_works_and_is_audited(as_role):
    _, _, change_id = created(as_role)
    _drop_phone_on_file(change_id)
    body = {**APPROVE, "called_number": "+91 98200 99999", "number_source": SOURCE}
    ok = as_role("reviewer").post(f"/api/bank-changes/{change_id}/approve", json=body)
    assert ok.status_code == 200, ok.text
    assert change_row(change_id)["status"] == "awaiting_second"
    [line] = db.conn().execute("SELECT detail FROM audit WHERE run_id = ? AND action = 'bank_change_approved'",
                               (change_id,)).fetchall()
    detail = json.loads(line["detail"])
    assert detail["called_number"] == "+91 98200 99999" and detail["number_source"] == SOURCE


def test_a_number_given_when_one_is_on_file_is_ignored_and_the_audit_says_on_file(as_role):
    _, _, change_id = created(as_role)
    body = {**APPROVE, "called_number": "+91 70000 00001", "number_source": SOURCE}
    assert as_role("reviewer").post(f"/api/bank-changes/{change_id}/approve", json=body).status_code == 200
    [line] = db.conn().execute("SELECT detail FROM audit WHERE run_id = ? AND action = 'bank_change_approved'",
                               (change_id,)).fetchall()
    detail = json.loads(line["detail"])
    assert detail["number_source"] == "on_file" and detail["called_number"] == ON_FILE["contact_phone"]


@pytest.mark.parametrize("extra", [
    {"called_number": "+91 98200 99999", "number_source": "too short"},
    {"called_number": "+91 98200 99999", "number_source": "x" * 201},
    {"called_number": "call me maybe", "number_source": SOURCE},
    {"called_number": "12345", "number_source": SOURCE},
    {"called_number": "1" * 41, "number_source": SOURCE},
    {"called_number": "+91 98200 99999", "number_source": " " * 10},  # trimmed first (H1 review M1)
    {"called_number": "+91 98200 99999", "number_source": "   short   "},
    {"called_number": "+(12)-3", "number_source": SOURCE},  # six characters, three digits (H1 review M5)
    {"called_number": "((((((123456", "number_source": SOURCE},
    {"called_number": "98 + 7654321", "number_source": SOURCE},
])
def test_a_bad_number_or_source_is_a_422(as_role, extra):
    _, _, change_id = created(as_role)
    _drop_phone_on_file(change_id)
    response = as_role("reviewer").post(f"/api/bank-changes/{change_id}/approve", json={**APPROVE, **extra})
    assert response.status_code == 422
    assert change_row(change_id)["status"] == "awaiting_first"


# ------------------------------------------------------------------ no full account number in the vendor list (BP)

def test_the_vendor_list_has_no_full_account_number_or_iban(as_role):
    _, vendor_id, change_id = created(as_role)
    as_role("reviewer").post(f"/api/bank-changes/{change_id}/approve", json=APPROVE)
    as_role("admin").post(f"/api/bank-changes/{change_id}/confirm")
    text = as_role("viewer").get("/api/vendors").text
    row = [v for v in json.loads(text) if v["id"] == vendor_id][0]
    assert "bank_key" not in row
    for secret in ("50200041873365", NEW_BANK["account_number"], OLD_KEY, NEW_KEY):
        assert secret not in text
    assert vendor_row(vendor_id)["bank_key"] == NEW_KEY  # kept in the database


def test_no_account_number_from_a_scanned_letter_in_the_vendor_list(as_role):
    vendor = as_role("vendor")
    run_id = submit_and_wait(vendor, "02_happy_india_scanned")
    key = db.conn().execute("SELECT bank_key FROM vendors WHERE run_id = ?", (run_id,)).fetchone()["bank_key"]
    assert key
    text = as_role("viewer").get("/api/vendors").text
    assert key not in text and "912020045518273" not in text


# ------------------------------------------------------------------ a phone on file must be a phone (H1 review I3)

def _set_phone_on_file(change_id: str, phone) -> None:
    row = db.conn().execute("SELECT r.id, r.submission FROM bank_changes b JOIN vendors v ON v.id = b.vendor_id "
                            "JOIN runs r ON r.id = v.run_id WHERE b.id = ?", (change_id,)).fetchone()
    sub = json.loads(row["submission"])
    sub["contact"]["phone"] = phone
    db.conn().execute("UPDATE runs SET submission = ? WHERE id = ?", (json.dumps(sub), row["id"]))


@pytest.mark.parametrize("phone", ["n/a", "see email", "   ", "12345", "0000000"])
def test_a_phone_on_file_that_is_not_a_phone_does_not_count(as_role, phone):
    _, _, change_id = created(as_role)
    _set_phone_on_file(change_id, phone)
    reviewer = as_role("reviewer")
    assert reviewer.get(f"/api/bank-changes/{change_id}").json()["contact_phone"] is None
    refused = reviewer.post(f"/api/bank-changes/{change_id}/approve", json=APPROVE)
    assert refused.status_code == 409 and refused.json() == {"detail": NO_PHONE}
    body = {**APPROVE, "called_number": "+91 98200 99999", "number_source": SOURCE}
    assert reviewer.post(f"/api/bank-changes/{change_id}/approve", json=body).status_code == 200
    [line] = db.conn().execute("SELECT detail FROM audit WHERE run_id = ? AND action = 'bank_change_approved'",
                               (change_id,)).fetchall()
    detail = json.loads(line["detail"])
    assert detail["called_number"] == "+91 98200 99999" and detail["number_source"] == SOURCE
    assert detail["phone_on_file"] is None


def test_phone_ok_rules():
    from app.checks import phone_ok

    for good in ("+91 98200 11223", "(020) 7946 0958", "+44 (0)20 7946 0958", "+1-312-555-0148", "202.555.0143",
                 "1234567", "123456789012345", "+91  98200 11223"):  # repeated spaces count as one (M5)
        assert phone_ok(good), good
    for bad in ("n/a", "", None, 1234567, "123456", "1234567890123456", "((((((123456", "+(12)-3", "000000000",
                "98765 4321 ext 2", "98 + 7654321", "1-2-3-4-5-6",
                "(12)(34) 567890", "91 98200 11223-", "++91 98200 11223", "()1234567"):
        assert not phone_ok(bad), bad
    assert phone_ok(" +91 98200 11223 ")  # spaces around it are trimmed
