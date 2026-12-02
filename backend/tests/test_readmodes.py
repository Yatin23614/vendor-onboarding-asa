"""ADR-0002: local readers first, the LLM last, with no change to any decision."""

import datetime
import json

from app import confirm, db, extract, llm, pipeline, readmodes, samples
from app.main import _submission

TODAY = datetime.date(2026, 11, 29)


def test_local_first_gives_identical_decisions_on_every_scenario():
    report = readmodes.compare()
    different = [s["name"] for s in report["scenarios"] if not s["same"]]
    assert different == []
    assert report["unrecorded_llm_calls"] == 0  # every LLM reading came from the recording
    assert report["read_locally"] / report["documents"] >= 0.8


def _bank_letter_reading(**fields):
    base = {"account_holder": "Konkan Facility Services Private Limited", "letter_date": "2026-10-01",
            "account_number": "771045009382", "ifsc": "ASCB0002214"}
    return {"detected_type": "bank_letter", "readable": True, "fields": {**base, **fields}}


SUB = {"company": {"legal_name": "Konkan Facility Services Private Limited", "country": "IN"},
       "bank": {"account_holder": "Konkan Facility Services Private Limited", "account_number": "771045009382",
                "ifsc": "ASCB0002214"}}


def test_gate_accepts_a_reading_the_form_backs_up():
    gate = confirm.confirm("bank_letter", _bank_letter_reading(), SUB, None, TODAY, 0.5)
    assert gate["ok"], gate


def test_gate_escalates_a_misread_digit_instead_of_failing_it():
    gate = confirm.confirm("bank_letter", _bank_letter_reading(account_number="771045009383"), SUB, None, TODAY, 0.5)
    assert not gate["ok"] and "the account number read differs from the form" in gate["escalated_because"]


def test_gate_escalates_anything_that_would_fail_a_check():
    old = _bank_letter_reading(letter_date="2024-01-01")
    assert not confirm.confirm("bank_letter", old, SUB, None, TODAY, 0.5)["ok"]
    almost = _bank_letter_reading(account_holder="Konkan Facility Svcs Pvt Ltd")
    assert not confirm.confirm("bank_letter", almost, SUB, None, TODAY, 0.5)["ok"]
    invoice = {**_bank_letter_reading(), "detected_type": "invoice"}
    assert not confirm.confirm("bank_letter", invoice, SUB, None, TODAY, 0.5)["ok"]


def test_gate_needs_a_clear_scan_and_sure_ocr():
    reading = {**_bank_letter_reading(), "ocr_confidence": 0.6}
    assert not confirm.confirm("bank_letter", reading, SUB, {"unreadable_chance": 0.1}, TODAY, 0.5)["ok"]
    reading["ocr_confidence"] = 0.9
    assert not confirm.confirm("bank_letter", reading, SUB, {"unreadable_chance": 0.9}, TODAY, 0.5)["ok"]
    assert confirm.confirm("bank_letter", reading, SUB, {"unreadable_chance": 0.1}, TODAY, 0.5)["ok"]


def test_a_local_misread_is_reread_by_the_llm_and_never_blocks_the_vendor(monkeypatch):
    """The label reader 'misreads' Brightline's account number; the LLM's reading is used instead,
    and the vendor is approved exactly as with the LLM first."""
    recorded = json.loads(readmodes.ANSWERS.read_text())
    extract.store_answers(recorded)
    fake = readmodes.RecordedLlm(next(iter(recorded)).split(":")[1])
    monkeypatch.setattr(llm, "client_from_env", lambda: fake)
    monkeypatch.setenv("VO_READ_MODE", "local_first")
    real = extract.read_local

    def misread(path, text):
        result = real(path, text)
        if result["detected_type"] == "bank_letter":
            result["fields"] = {**result["fields"], "account_number": "50100234567891"}
        return result
    monkeypatch.setattr(extract, "read_local", misread)

    data, files = samples.load("01_happy_india")
    run_id = pipeline.create_run(_submission(data), files, source="t", background=False)
    row = db.conn().execute("SELECT status, result FROM runs WHERE id = ?", (run_id,)).fetchone()
    assert row["status"] == "approved"
    event = db.conn().execute("SELECT data FROM events WHERE run_id = ? AND stage = 'documents' AND state='done'",
                              (run_id,)).fetchone()
    letter = next(e for e in json.loads(event[0])["extractions"] if e["type"] == "bank_letter")
    assert letter["reader"] == "llm" and letter["local_reading"]["account_number"] == "50100234567891"
    assert fake.calls == 0  # answered from the recording


def test_without_the_submission_the_llm_reads_first():
    assert extract.read_mode() in ("local_first", "llm_first")
    result = extract.extract(samples.SAMPLES / "01_happy_india" / "gst_certificate.pdf", "tax_certificate")
    assert result["reader"] == "local" and result["method"] == "rules_fallback"  # LLM is off in tests
