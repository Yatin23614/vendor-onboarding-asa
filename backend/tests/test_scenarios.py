"""Every demo scenario gives the decision it is meant to, for the reason it is meant to."""

import json

import pytest

from app import db, pipeline, samples
from app.main import _merge, _submission


def run(name: str):
    data, files = samples.load(name)
    run_id = pipeline.create_run(_submission(data), files, source=f"sample:{name}", background=False)
    return run_id, _result(run_id)


def _result(run_id):
    row = db.conn().execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    assert row["status"] != "error", db.conn().execute("SELECT summary FROM events WHERE stage='error'").fetchall()
    return json.loads(row["result"])


def resubmit(name: str, run_id: str):
    row = dict(db.conn().execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
    row["submission"] = json.loads(row["submission"])
    patch, files = samples.load_patch(name)
    new_id = pipeline.create_run(_submission(_merge(row["submission"], patch)), files, source="resubmission",
                                 parent=row, background=False)
    return new_id, _result(new_id)


def failing(result):
    return {c["id"]: c for c in result["checks"] if c["result"] in ("failed", "review")}


def test_happy_india_is_approved_and_added_to_vendor_master():
    run_id, result = run("01_happy_india")
    assert result["decision"]["status"] == "approved"
    assert failing(result) == {}
    vendor = db.conn().execute("SELECT * FROM vendors WHERE run_id = ?", (run_id,)).fetchone()
    assert vendor["legal_name"] == "Brightline Logistics Pvt. Ltd."
    assert result["message"]["subject"].startswith("You're set up as a vendor")


def test_running_the_same_vendor_twice_is_caught_as_a_duplicate():
    run("01_happy_india")
    _, second = run("01_happy_india")
    assert second["decision"]["status"] == "rejected"
    assert "duplicate_vendor" in failing(second)
    assert "already belongs to vendor" in failing(second)["duplicate_vendor"]["reason"]


def test_scanned_letter_without_llm_goes_to_a_person_not_a_guess():
    _, result = run("02_happy_germany_scanned")
    assert result["decision"]["status"] == "pending"
    assert result["decision"]["pending_kind"] == "internal_review"
    assert set(failing(result)) == {"readable:bank_letter"}
    assert "nothing you need to do" in result["message"]["body"]


def test_personal_bank_account_asks_for_company_account_then_approves():
    run_id, result = run("03_edge_personal_bank_account")
    assert result["decision"]["pending_kind"] == "vendor_action"
    assert set(failing(result)) == {"holder:form", "holder:bank_letter"}
    assert len(result["decision"]["requests"]) == 1  # both checks ask for the same thing: ask once
    assert "held in the name of Kestrel Facility Services Ltd" in result["message"]["body"]

    _, second = resubmit("03_edge_personal_bank_account", run_id)
    assert second["decision"]["status"] == "approved", failing(second)


def test_uk_vat_number_for_german_company_is_explained_then_approves():
    run_id, result = run("04_edge_wrong_country_tax_id")
    bad = failing(result)
    assert result["decision"]["pending_kind"] == "vendor_action"
    assert bad["tax_id_format"]["evidence"]["detected_country"] == "GB"
    assert "United Kingdom number" in bad["tax_id_format"]["request"]
    assert bad["name:tax_certificate"]["result"] == "review"  # 'Ltd' certificate for a 'GmbH'

    _, second = resubmit("04_edge_wrong_country_tax_id", run_id)
    assert second["decision"]["status"] == "approved", failing(second)


def test_borrowed_gstin_is_rejected_without_telling_how():
    _, result = run("05_edge_borrowed_gstin")
    bad = failing(result)
    assert result["decision"]["status"] == "rejected"
    assert bad["tax_registry"]["severity"] == "blocker"
    assert "SAHYADRI CASTINGS" in bad["tax_registry"]["reason"]
    assert bad["pan_in_gstin"]["result"] == "review"
    # Surface checks all passed: only cross-references caught it.
    passed = {c["id"] for c in result["checks"] if c["result"] == "passed"}
    assert {"tax_id_format", "name:tax_certificate", "tax_id:certificate"} <= passed


def test_shared_bank_account_is_rejected_and_vendor_not_told_why():
    _, result = run("06_edge_shared_bank_account")
    bad = failing(result)
    assert result["decision"]["status"] == "rejected"
    assert set(bad) == {"shared_bank_account"}
    assert "V-1017" in bad["shared_bank_account"]["reason"]
    body = result["message"]["body"]
    assert "V-1017" not in body and "Summit" not in body and "bank" not in body.lower()


def test_invoice_uploaded_as_bank_proof_is_spotted_then_approves():
    run_id, result = run("07_edge_wrong_document")
    bad = failing(result)
    assert set(bad) == {"doc_type:bank_letter"}
    assert bad["doc_type:bank_letter"]["evidence"]["detected"] == "invoice"
    _, second = resubmit("07_edge_wrong_document", run_id)
    assert second["decision"]["status"] == "approved", failing(second)


@pytest.mark.parametrize("name", [s["name"] for s in samples.list_samples()])
def test_every_stage_reports_start_and_end(name):
    run_id, _ = run(name)
    events = db.conn().execute("SELECT stage, state FROM events WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
    stages = [s for s, _ in pipeline.STAGES]
    done = [e["stage"] for e in events if e["state"] == "done" and e["stage"] in stages]
    assert done == stages
    assert events[-1]["stage"] == "complete"
