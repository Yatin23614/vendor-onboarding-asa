"""Every demo scenario gives the decision it is meant to, for the reason it is meant to."""

import json

import httpx
import pytest

from app import db, pipeline, samples, scan
from app.main import _merge, _submission


LIVE_CALLS: list[str] = []


@pytest.fixture(autouse=True, params=["off", "live_404"])
def verifiers(request, monkeypatch):
    """Every scenario gives the same decision with the outside checks off and with them live (the compose
    default) while every outside service answers 404: sample runs never call outside services."""
    from app.verify import base

    LIVE_CALLS.clear()
    monkeypatch.setenv("VO_VERIFIERS", "live" if request.param == "live_404" else "off")

    def answer_404(req):
        LIVE_CALLS.append(str(req.url))
        return httpx.Response(404)

    monkeypatch.setattr(base, "new_client", lambda: httpx.Client(transport=httpx.MockTransport(answer_404)))
    yield request.param
    assert LIVE_CALLS == [], f"a sample run called an outside service: {LIVE_CALLS}"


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


needs_ocr = pytest.mark.skipif(scan.ocr_engine() is None, reason="no OCR engine installed")


@needs_ocr
def test_scanned_letter_without_llm_is_read_by_ocr():
    run_id, result = run("02_happy_india_scanned")
    assert result["decision"]["status"] == "approved", failing(result)
    docs = db.conn().execute("SELECT data FROM events WHERE run_id = ? AND stage = 'documents' AND state = 'done'",
                             (run_id,)).fetchone()
    letter = next(e for e in json.loads(docs[0])["extractions"] if e["type"] == "bank_letter")
    assert letter["method"].startswith("ocr_")
    assert letter["fields"]["ifsc"] == "DKHB0004271" and letter["fields"]["account_number"] == "912020045518273"


def test_scanned_letter_with_no_llm_and_no_ocr_goes_to_a_person_not_a_guess(monkeypatch):
    monkeypatch.setenv("OCR_ENGINE", "off")
    _, result = run("02_happy_india_scanned")
    assert result["decision"]["pending_kind"] == "internal_review"
    assert set(failing(result)) == {"readable:bank_letter"}
    assert "nothing you need to do" in result["message"]["body"]


@needs_ocr
def test_edited_bank_letter_matches_everything_but_is_caught_by_its_pixels():
    _, result = run("08_edge_edited_scan")
    bad = failing(result)
    assert result["decision"]["pending_kind"] == "internal_review"
    assert set(bad) == {"scan_edited:bank_letter"}  # every field cross-check passed
    assert bad["scan_edited:bank_letter"]["evidence"]["ela_map"].endswith(".png")
    assert "nothing you need to do" in result["message"]["body"]  # the vendor is not told


def test_unreadable_photo_asks_for_a_clearer_copy_then_approves():
    run_id, result = run("09_edge_blurry_photo")
    bad = failing(result)
    assert result["decision"]["pending_kind"] == "vendor_action"
    assert set(bad) == {"scan_quality:bank_letter"}  # not "wrong document", not a guess
    assert "too hard to read" in bad["scan_quality:bank_letter"]["request"]
    _, second = resubmit("09_edge_blurry_photo", run_id)
    assert second["decision"]["status"] == "approved", failing(second)


def test_personal_bank_account_asks_for_company_account_then_approves():
    run_id, result = run("03_edge_personal_bank_account")
    assert result["decision"]["pending_kind"] == "vendor_action"
    assert set(failing(result)) == {"holder:form", "holder:bank_letter"}
    assert len(result["decision"]["requests"]) == 1  # both checks ask for the same thing: ask once
    assert "held in the name of Konkan Facility Services Private Limited" in result["message"]["body"]

    _, second = resubmit("03_edge_personal_bank_account", run_id)
    assert second["decision"]["status"] == "approved", failing(second)


def test_pan_typed_as_the_gstin_is_explained_then_approves():
    run_id, result = run("04_edge_wrong_type_tax_id")
    bad = failing(result)
    assert result["decision"]["pending_kind"] == "vendor_action"
    assert set(bad) == {"tax_id_format", "tax_id:certificate"}  # both ask the vendor; nothing goes to a person
    assert bad["tax_id_format"]["evidence"]["detected_kind"] == "pan"
    assert "is your PAN, not your GSTIN" in bad["tax_id_format"]["request"]
    assert bad["tax_id:certificate"]["evidence"]["document"] == "07AAECY4410M1Z5"  # the certificate shows the GSTIN
    skipped = {c["id"]: c for c in result["checks"] if c["result"] == "skipped"}
    assert "tax_registry" in skipped  # not a GSTIN, so it isn't looked up

    _, second = resubmit("04_edge_wrong_type_tax_id", run_id)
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


def test_a_sample_run_in_live_mode_skips_each_outside_check_with_a_plain_reason(verifiers):
    _, result = run("01_happy_india")
    external = {c["id"]: c for c in result["checks"] if c["id"].startswith("external:")}
    if verifiers == "off":
        assert external == {}
        return
    assert set(external) == {"external:ifsc"}
    assert external["external:ifsc"]["result"] == "skipped"
    assert external["external:ifsc"]["reason"] == "Sample data — not checked against outside services."
    assert result["decision"]["status"] == "approved"


def test_a_resubmitted_sample_is_still_sample_data(verifiers):
    run_id, _ = run("07_edge_wrong_document")
    _, second = resubmit("07_edge_wrong_document", run_id)
    external = [c for c in second["checks"] if c["id"].startswith("external:")]
    assert all(c["result"] == "skipped" for c in external)


# ---------------------------------------------------------------- the UK, German and US vendors (ADR-0011)

@needs_ocr
def test_german_scanned_letter_without_llm_is_read_by_ocr_and_approved():
    run_id, result = run("10_happy_germany_scanned")
    assert result["decision"]["status"] == "approved", failing(result)
    docs = db.conn().execute("SELECT data FROM events WHERE run_id = ? AND stage = 'documents' AND state = 'done'",
                             (run_id,)).fetchone()
    letter = next(e for e in json.loads(docs[0])["extractions"] if e["type"] == "bank_letter")
    assert letter["method"].startswith("ocr_") and letter["fields"]["iban"].replace(" ", "").startswith("DE")


def test_german_scan_with_no_llm_and_no_ocr_goes_to_a_person(monkeypatch):
    monkeypatch.setenv("OCR_ENGINE", "off")
    _, result = run("10_happy_germany_scanned")
    assert result["decision"]["pending_kind"] == "internal_review"
    assert set(failing(result)) == {"readable:bank_letter"}


def test_uk_personal_bank_account_asks_for_company_account_then_approves():
    run_id, result = run("11_edge_personal_bank_account_uk")
    assert result["decision"]["pending_kind"] == "vendor_action"
    assert set(failing(result)) == {"holder:form", "holder:bank_letter"}
    assert len(result["decision"]["requests"]) == 1
    assert "held in the name of Kestrel Facility Services Ltd" in result["message"]["body"]
    _, second = resubmit("11_edge_personal_bank_account_uk", run_id)
    assert second["decision"]["status"] == "approved", failing(second)


def test_uk_vat_number_for_german_company_is_explained_then_approves():
    run_id, result = run("12_edge_wrong_country_tax_id")
    bad = failing(result)
    assert result["decision"]["pending_kind"] == "vendor_action"
    assert bad["tax_id_format"]["evidence"]["detected_country"] == "GB"
    assert "is from the United Kingdom" in bad["tax_id_format"]["request"]
    assert "German VAT ID (USt-IdNr.)" in bad["tax_id_format"]["request"]
    assert bad["name:tax_certificate"]["result"] == "review"  # 'Ltd' certificate for a 'GmbH'
    _, second = resubmit("12_edge_wrong_country_tax_id", run_id)
    assert second["decision"]["status"] == "approved", failing(second)


def test_us_shared_bank_account_is_rejected_and_vendor_not_told_why():
    _, result = run("13_edge_shared_bank_account_us")
    bad = failing(result)
    assert result["decision"]["status"] == "rejected"
    assert set(bad) == {"shared_bank_account"}
    assert "V-1031" in bad["shared_bank_account"]["reason"]
    body = result["message"]["body"]
    assert "V-1031" not in body and "Summit" not in body and "bank" not in body.lower()


@needs_ocr
def test_uk_edited_bank_letter_is_caught_by_its_pixels():
    _, result = run("14_edge_edited_scan_uk")
    bad = failing(result)
    assert result["decision"]["pending_kind"] == "internal_review"
    assert set(bad) == {"scan_edited:bank_letter"}
    assert "nothing you need to do" in result["message"]["body"]


@pytest.mark.parametrize("name, country", [("10_happy_germany_scanned", "DE"), ("11_edge_personal_bank_account_uk", "GB"),
                                           ("13_edge_shared_bank_account_us", "US"), ("01_happy_india", "IN")])
def test_each_sample_asks_its_countrys_outside_service_only(verifiers, name, country):
    from app import countries

    _, result = run(name)
    external = {c["id"] for c in result["checks"] if c["id"].startswith("external:")}
    if verifiers == "off":
        assert external == set()
    else:  # live mode: sample data is never sent, one skipped row per service the form would use
        sub = samples.load(name)[0]
        expected = set()
        for service in countries.COUNTRIES[country].verifiers:
            key = {"vies": "tax", "companies_house": "company", "ifsc": "bank"}[service]
            field = {"vies": "tax_id", "companies_house": "registration_number", "ifsc": "ifsc"}[service]
            if (sub.get(key) or {}).get(field):
                expected.add(f"external:{service}")
        assert external == expected


def test_certificate_changed_after_signing_goes_to_a_person_and_the_vendor_is_not_told_why():
    """ADR-0012: the signature is genuine, but the file was changed after it was signed."""
    _, result = run("15_edge_signed_certificate_changed")
    bad = failing(result)
    assert result["decision"]["pending_kind"] == "internal_review"
    assert set(bad) == {"signature:tax_certificate"}  # every field, the registry and the other files are fine
    assert bad["signature:tax_certificate"]["evidence"]["signer"] == "Test GSTN CA signing service"
    assert "nothing you need to do" in result["message"]["body"]
    assert "sign" not in result["message"]["body"].lower()
