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


def test_changed_sections_ignores_empty_values():
    assert pipeline.changed_sections({"bank": {"iban": None, "bank_name": "X"}}, {"bank": {"bank_name": "X"}}) == []
    assert pipeline.changed_sections({"contact": {"phone": "1"}}, {"contact": {"phone": "2"}}) == ["contact"]
