"""Security H1: one reviewer must not be able to change a vendor's bank (or contact) details in a correction and
then approve the run alone. A staff change to those details always goes to review, and whoever made it can't
approve; someone else can. Rejecting stays open to them (it never moves money)."""

import json

from app import db, pipeline, samples
from app.main import _submission
from tests.test_permissions import _settle

NAME = "03_edge_personal_bank_account"


def _vendor_run() -> str:
    """A real (not sample) vendor run that waits on the vendor: the personal bank account case."""
    data, files = samples.load(NAME)
    run_id = pipeline.create_run(_submission(data), files, source="form", background=False)
    assert db.conn().execute("SELECT pending_kind FROM runs WHERE id = ?", (run_id,)).fetchone()[0] == "vendor_action"
    return run_id


def _resubmit(client, run_id: str, patch: dict, with_letter: bool = True) -> str:
    files = {}
    if with_letter:
        files["bank_letter"] = ("bank_letter_company.pdf", (samples.SAMPLES / NAME / "bank_letter_company.pdf").read_bytes(),
                                "application/pdf")
    response = client.post(f"/api/runs/{run_id}/resubmit", data={"submission": json.dumps(patch)}, files=files or None)
    assert response.status_code == 200, response.text
    _settle()
    return response.json()["run_id"]


def _row(run_id: str):
    row = db.conn().execute("SELECT status, pending_kind, result FROM runs WHERE id = ?", (run_id,)).fetchone()
    return row["status"], row["pending_kind"], {c["id"]: c for c in json.loads(row["result"])["checks"]}


def _fix() -> dict:
    patch, _ = samples.load_patch(NAME)
    patch.pop("documents", None)
    return patch


def test_a_staff_bank_change_goes_to_review_and_its_author_cannot_approve(as_role):
    reviewer, admin = as_role("reviewer"), as_role("admin")
    second = _resubmit(reviewer, _vendor_run(), _fix())
    status, kind, checks = _row(second)
    # The same correction sent by the vendor is approved by the rules (test_scenarios); sent by staff it waits.
    assert (status, kind) == ("pending", "internal_review")
    row = checks["staff_changed_bank_or_contact"]
    assert row["result"] == "review" and row["evidence"]["changed_by"] == ["reviewer@example.test"]
    audit = db.conn().execute("SELECT actor, detail FROM audit WHERE run_id = ? AND action = 'submission_received'",
                              (second,)).fetchone()
    assert audit["actor"] == "reviewer@example.test"
    assert json.loads(audit["detail"])["changed"] == ["bank"]

    refused = reviewer.post(f"/api/runs/{second}/review", json={"action": "approve", "note": "looks fine"})
    assert refused.status_code == 409
    assert refused.json()["detail"] == pipeline.SELF_APPROVAL
    assert db.conn().execute("SELECT status FROM runs WHERE id = ?", (second,)).fetchone()[0] == "pending"

    approved = admin.post(f"/api/runs/{second}/review", json={"action": "approve", "note": "checked the letter"})
    assert approved.status_code == 200 and approved.json()["status"] == "approved"


def test_a_staff_change_stays_guarded_through_later_corrections(as_role):
    reviewer, admin = as_role("reviewer"), as_role("admin")
    # The reviewer changes only the contact email (still waiting on the vendor), then the vendor sends the
    # real fix. The reviewer's change is still in the chain, so the run waits on review and they can't approve.
    second = _resubmit(reviewer, _vendor_run(), {"contact": {"email": "accounts@kestrel-fs.example"}},
                       with_letter=False)
    assert _row(second)[:2] == ("pending", "vendor_action")
    row = dict(db.conn().execute("SELECT * FROM runs WHERE id = ?", (second,)).fetchone())
    row["submission"] = json.loads(row["submission"])
    patch, files = samples.load_patch(NAME)
    patch["contact"].pop("email")
    third = pipeline.create_run(_submission(pipeline.merge(row["submission"], patch)), files, source="resubmission",
                                parent=row, background=False, actor="vendor")
    assert pipeline.staff_guarded_changes(third) == ["reviewer@example.test"]
    assert _row(third)[:2] == ("pending", "internal_review")
    assert reviewer.post(f"/api/runs/{third}/review", json={"action": "approve", "note": "fine"}).status_code == 409
    assert admin.post(f"/api/runs/{third}/review", json={"action": "approve", "note": "fine"}).status_code == 200


def test_the_author_of_a_staff_bank_change_may_still_reject(as_role):
    reviewer = as_role("reviewer")
    second = _resubmit(reviewer, _vendor_run(), _fix())
    response = reviewer.post(f"/api/runs/{second}/review", json={"action": "reject", "note": "wrong account"})
    assert response.status_code == 200 and response.json()["status"] == "rejected"


def test_a_staff_correction_that_leaves_bank_and_contact_alone_is_not_guarded(as_role):
    reviewer = as_role("reviewer")
    first = _vendor_run()
    second = _resubmit(reviewer, first, {"category": "goods"}, with_letter=False)
    assert pipeline.guarded_changes_by(second) == []
    assert "staff_changed_bank_or_contact" not in _row(second)[2]


def test_a_vendor_correction_is_not_a_staff_change():
    first = _vendor_run()
    row = dict(db.conn().execute("SELECT * FROM runs WHERE id = ?", (first,)).fetchone())
    row["submission"] = json.loads(row["submission"])
    patch, files = samples.load_patch(NAME)
    second = pipeline.create_run(_submission(pipeline.merge(row["submission"], patch)), files, source="resubmission",
                                 parent=row, background=False, actor="vendor")
    assert pipeline.guarded_changes_by(second) == ["vendor"]
    assert pipeline.staff_guarded_changes(second) == []
    assert _row(second)[0] == "approved"


def test_older_audit_lines_without_changed_are_worked_out_from_the_runs():
    first = _vendor_run()
    row = dict(db.conn().execute("SELECT * FROM runs WHERE id = ?", (first,)).fetchone())
    row["submission"] = json.loads(row["submission"])
    merged = pipeline.merge(row["submission"], {"bank": {"account_number": "55102939"}})
    second = pipeline.create_run(_submission(merged), {}, source="resubmission", parent=row, background=False,
                                 actor="someone@example.test")
    # The audit table is never updated; the fallback is checked directly on the diff it uses.
    assert pipeline.changed_sections(row["submission"], merged) == ["bank"]
    assert pipeline.guarded_changes_by(second) == ["someone@example.test"]


def test_a_pre_adr_indian_run_with_bank_country_is_not_a_bank_change(as_role):
    """Review I1: Indian runs stored before ADR-0009 hold bank.bank_country "IN", which today's Bank model drops.
    A staff correction that changes only the GSTIN must not be logged as a bank change, nor need a second person."""
    reviewer = as_role("reviewer")
    first = _vendor_run()
    stored = json.loads(db.conn().execute("SELECT submission FROM runs WHERE id = ?", (first,)).fetchone()[0])
    stored["bank"]["bank_country"] = "IN"  # as the forms sent it before ADR-0009
    with db.transaction() as t:
        t.execute("UPDATE runs SET submission = ? WHERE id = ?", (db.dumps(stored), first))
    second = _resubmit(reviewer, first, {"tax": {"tax_id": "27AABCK7319D1ZZ"}}, with_letter=False)
    audit = db.conn().execute("SELECT detail FROM audit WHERE run_id = ? AND action = 'submission_received'",
                              (second,)).fetchone()
    assert json.loads(audit["detail"])["changed"] == []
    assert pipeline.guarded_changes_by(second) == []
    assert "staff_changed_bank_or_contact" not in _row(second)[2]


def test_two_stored_pre_adr_runs_are_still_compared_key_by_key():
    assert pipeline.changed_sections({"bank": {"iban": "GB1"}}, {"bank": {"iban": "GB2"}}) == ["bank"]
    assert pipeline.changed_sections({"bank": {"bank_country": "IN", "ifsc": "X"}}, {"bank": {"ifsc": "X"}}) == []


def test_changed_sections_ignores_empty_values():
    assert pipeline.changed_sections({"bank": {"iban": None, "bank_name": "X"}}, {"bank": {"bank_name": "X"}}) == []
    assert pipeline.changed_sections({"contact": {"phone": "1"}}, {"contact": {"phone": "2"}}) == ["contact"]


def _staff_sent_review_run(monkeypatch, actor: str = "reviewer@example.test") -> str:
    """A real (not sample) run sent by a staff member through the staff form that waits on internal review."""
    monkeypatch.setenv("OCR_ENGINE", "off")  # the scan can't be read, so it waits for a person
    data, files = samples.load("02_happy_india_scanned")
    run_id = pipeline.create_run(_submission(data), files, source="form", actor=actor, background=False)
    assert db.conn().execute("SELECT pending_kind FROM runs WHERE id = ?", (run_id,)).fetchone()[0] == "internal_review"
    return run_id


def test_the_staff_member_who_sent_a_run_cannot_approve_it_alone(as_role, monkeypatch):
    """Final review I2: the H1 exploit without the correction step. The sender is refused with the same 409;
    someone else can approve, and the sender may still reject."""
    reviewer, admin = as_role("reviewer"), as_role("admin")
    run_id = _staff_sent_review_run(monkeypatch)
    assert pipeline.staff_submitter(run_id) == "reviewer@example.test"
    assert reviewer.get(f"/api/runs/{run_id}").json()["cannot_approve"] == ["reviewer@example.test"]
    refused = reviewer.post(f"/api/runs/{run_id}/review", json={"action": "approve", "note": "looks fine"})
    assert refused.status_code == 409 and refused.json()["detail"] == pipeline.SELF_APPROVAL
    assert db.conn().execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()[0] == "pending"
    assert admin.post(f"/api/runs/{run_id}/review", json={"action": "approve", "note": "checked"}).status_code == 200


def test_the_sender_may_still_reject_their_own_run(as_role, monkeypatch):
    reviewer = as_role("reviewer")
    run_id = _staff_sent_review_run(monkeypatch)
    response = reviewer.post(f"/api/runs/{run_id}/review", json={"action": "reject", "note": "wrong vendor"})
    assert response.status_code == 200 and response.json()["status"] == "rejected"


def test_the_sender_stays_refused_after_a_vendor_correction(as_role, monkeypatch):
    reviewer = as_role("reviewer")
    first = _staff_sent_review_run(monkeypatch)
    row = dict(db.conn().execute("SELECT * FROM runs WHERE id = ?", (first,)).fetchone())
    row["submission"] = json.loads(row["submission"])
    db.conn().execute("UPDATE runs SET status = 'pending', pending_kind = 'vendor_action' WHERE id = ?", (first,))
    _, files = samples.load("02_happy_india_scanned")
    second = pipeline.create_run(_submission(row["submission"]), files, source="resubmission", parent=row,
                                 background=False, actor="vendor")
    assert pipeline.staff_submitter(second) == "reviewer@example.test"
    assert "reviewer@example.test" in pipeline.cannot_approve(second)


def test_vendor_and_sample_runs_have_no_staff_sender(as_role, monkeypatch):
    reviewer = as_role("reviewer")
    assert pipeline.staff_submitter(_vendor_run()) is None  # sent by "vendor"
    # A built-in sample sent by a reviewer: exempt, so the demo can still be approved by the same person.
    monkeypatch.setenv("OCR_ENGINE", "off")
    sample = reviewer.post("/api/runs/sample/08_edge_edited_scan").json()["run_id"]
    _settle()
    assert db.conn().execute("SELECT pending_kind FROM runs WHERE id = ?", (sample,)).fetchone()[0] == "internal_review"
    assert pipeline.staff_submitter(sample) is None and pipeline.cannot_approve(sample) == []
    assert reviewer.post(f"/api/runs/{sample}/review", json={"action": "approve", "note": "demo"}).status_code == 200


def test_a_tidied_phone_is_not_a_contact_change():
    """M5 follow-up: phones are now stored tidied, so an older run's doubled space must not read as a change."""
    assert pipeline.changed_sections({"contact": {"phone": "+91  98200 11223"}},
                                     {"contact": {"phone": "+91 98200 11223"}}) == []
    assert pipeline.changed_sections({"contact": {"phone": "+91 98200 11223"}},
                                     {"contact": {"phone": "+91 98200 11224"}}) == ["contact"]
