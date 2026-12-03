"""The learned parts: each does what its card says, and none of them can change a decision on its own."""

import copy
import datetime
import json
from pathlib import Path

import pytest

from app import db, decide, names, person_names, pipeline, risk, samples, scan, timing
from app.main import _submission
from app.ml import cards, drift, shadow
from app.ml.metrics import auc, f1_threshold, platt

SAMPLES = samples.SAMPLES


def image_of(name):
    path = SAMPLES / name
    jpeg = scan.embedded_jpeg(path)
    return path, jpeg, scan.page_image(path, jpeg)


# ------------------------------------------------------------------ cards

def test_every_model_has_a_card_that_says_what_it_may_do():
    found = {c.name: c for c in cards.all_cards()}
    assert {"scan_quality", "scan_forgery", "names", "vendor_risk", "follow_up_timing"} <= set(found)
    for card in found.values():
        assert card.status in ("live", "shadow", "off") and card.allowed_to and card.trained_on


def test_model_card_unicode_is_stored_and_loaded_as_utf8(tmp_path, monkeypatch):
    monkeypatch.setattr(cards, 'MODELS', tmp_path)
    card = cards.Card(name='unicode_round_trip', title='Synthetic \u0905 issuer', kind='logistic', status='shadow',
                      purpose='Test', allowed_to='Flag only', trained_on='Synthetic')
    cards.save_card(card)
    assert json.loads(cards.path(card.name).read_bytes().decode('utf-8'))['title'] == card.title
    assert cards.load_card(card.name).title == card.title
    cards._cache.pop(card.name, None)


# ------------------------------------------------------------------ scan quality

def test_quality_model_separates_a_clear_scan_from_a_spoiled_one():
    model = scan.QualityModel.from_card()
    _, _, clear = image_of("02_happy_india_scanned/bank_letter_scan.pdf")
    assert model.unreadable_chance(scan.image_features(clear)) < 0.2
    for how in ("blur5", "dark", "glare"):
        assert model.unreadable_chance(scan.image_features(scan.degrade(clear, how))) > 0.8, how
    _, _, photo = image_of("09_edge_blurry_photo/cheque_photo.pdf")
    features = scan.image_features(photo)
    assert model.unreadable_chance(features) > 0.95
    assert model.problems(features)  # says why, in words


@pytest.mark.parametrize("name", ["01_happy_india/bank_confirmation.pdf", "06_edge_shared_bank_account/gst_certificate.pdf",
                                  "04_edge_wrong_type_tax_id/bank_letter.pdf"])
def test_a_clean_white_page_is_not_mistaken_for_glare(name):
    """Seen in the prompt test: clean white pages (as a phone scanner app makes them) scored 99% unreadable,
    'washed out by glare', because white paper itself counted as glare. Grey-paper glare is still caught."""
    model = scan.QualityModel.from_card()
    white = scan.page_image(SAMPLES / name)  # a clean render: pure-white paper
    features = scan.image_features(white)
    assert features["glare_share"] < 0.01
    assert model.unreadable_chance(features) < 0.2
    for how in ("jpeg", "small75", "tilt3"):  # still readable after an ordinary resave, shrink or tilt
        assert model.unreadable_chance(scan.image_features(scan.degrade(white, how))) < 0.8, how
    for how in ("blur5", "dark", "crop"):
        assert model.unreadable_chance(scan.image_features(scan.degrade(white, how))) > 0.8, how


def test_values_read_from_an_unreadable_image_are_never_used(monkeypatch):
    """Seen with Gemini: from the blurred cheque it 'read' a British company and IBAN that aren't there."""
    from app import extract

    invented = {"detected_type": "bank_letter", "method": "llm_vision", "readable": True, "notes": "", "cached": False,
                "fields": {"account_holder": "ACME PRESS COMMUNICATONS LIMITED", "iban": "GB90GBBK26123456789012"}}
    real_ask = extract._ask_llm
    monkeypatch.setattr(extract, "_ask_llm", lambda path, declared, text:
                        dict(invented) if declared == "bank_letter" else real_ask(path, declared, text))
    data, files = samples.load("09_edge_blurry_photo")
    run_id = pipeline.create_run(_submission(data), files, source="t", background=False)
    result = json.loads(db.conn().execute("SELECT result FROM runs WHERE id = ?", (run_id,)).fetchone()[0])
    bad = {c["id"] for c in result["checks"] if c["result"] in ("failed", "review")}
    assert bad == {"scan_quality:bank_letter"}  # no "account belongs to ACME" request to the vendor
    docs = db.conn().execute("SELECT data FROM events WHERE run_id = ? AND stage = 'documents' AND state = 'done'",
                             (run_id,)).fetchone()
    letter = next(e for e in json.loads(docs[0])["extractions"] if e["type"] == "bank_letter")
    assert letter["fields"] == {} and letter["discarded_fields"]["iban"].startswith("GB90")


# ------------------------------------------------------------------ editing

def test_ela_flags_the_pasted_account_number_and_not_the_genuine_scan():
    _, genuine, _ = image_of("02_happy_india_scanned/bank_letter_scan.pdf")
    _, edited, _ = image_of("08_edge_edited_scan/bank_letter_scan.pdf")
    assert scan.edited(scan.ela_score(genuine)) is False
    assert scan.edited(scan.ela_score(edited)) is True
    picture = scan.ela_map(edited, scan.forgery_threshold())
    assert picture[:8] == b"\x89PNG\r\n\x1a\n"


def test_ela_ignores_non_jpeg_input():
    assert scan.ela_score(b"%PDF-1.4") is None
    assert scan.ela_score(None) is None


def test_born_digital_pdfs_are_not_treated_as_scans(tmp_path):
    from app import extract

    result = extract.extract(SAMPLES / "01_happy_india" / "bank_confirmation.pdf", "bank_letter")
    assert result["scan"] is None


# ------------------------------------------------------------------ OCR

@pytest.mark.skipif(scan.ocr_engine() is None, reason="no OCR engine installed")
def test_ocr_reads_the_tilted_scan():
    _, _, image = image_of("02_happy_india_scanned/bank_letter_scan.pdf")
    text, confidence = scan.ocr(image)
    assert "NILGIRI SOFTWARE SOLUTIONS PRIVATE LIMITED" in text and confidence > 0.8


# ------------------------------------------------------------------ names across scripts

def test_cross_script_names_match_only_as_almost():
    assert names.compare("मीरा अय्यर", "Meera Iyer") == "almost"
    assert names.compare("सुरेश पाटिल", "Meera Iyer") == "different"
    assert person_names.same_name("अनीता कुलकर्णी", "Anita Kulkarni")
    assert names.looks_like_person("मीरा अय्यर")


def test_name_threshold_comes_from_the_card():
    assert person_names.threshold() == cards.load_card("names").params["threshold"]


# ------------------------------------------------------------------ risk score

SUB = json.loads((SAMPLES / "06_edge_shared_bank_account" / "submission.json").read_text())


def test_risk_facts_are_known_at_submission():
    f = risk.facts(SUB, {}, datetime.date(2026, 11, 29))
    assert f == {"category": "goods", "entity": "company", "spend": "25-100k", "age": "unknown",
                 "email": "company", "scanned": "no", "website": "no"}


def test_risk_model_found_the_planted_signals():
    """The history has a known truth planted in it; the live model must rank the strongest one first."""
    card = cards.load_card("vendor_risk_challenger") if cards.load_card(risk.CARD).kind != "logistic" else cards.load_card(risk.CARD)
    strongest = max(card.params["weights"].items(), key=lambda kv: kv[1])[0]
    assert strongest == "age=<6m"


def test_risky_profile_scores_higher_and_says_why():
    safe = risk.score(SUB, {}, "R-1", datetime.date(2026, 11, 29))
    risky_sub = copy.deepcopy(SUB)
    risky_sub["contact"]["email"] = "vindhya.supplies@gmail.com"
    risky_sub["annual_spend_usd"] = 400000
    young = {"incorporation_certificate": {"extraction": {"fields": {"incorporation_date": "2026-09-01"}}}}
    risky = risk.score(risky_sub, young, "R-2", datetime.date(2026, 11, 29))
    assert risky["chance"] > safe["chance"] and risky["band"] == "high"
    assert "Company is less than 6 months old" in risky["reasons"]
    assert shadow.summary("vendor_risk")["runs"] == 2  # the challenger scored both, in shadow


def test_risk_falls_back_to_the_challenger_when_lightgbm_is_missing(monkeypatch):
    if cards.load_card(risk.CARD).kind != "lightgbm":
        pytest.skip("logistic regression is live")
    monkeypatch.setattr(risk, "_load", lambda card: risk.LogisticRisk(card.params["weights"], card.params["bias"])
                        if card and card.kind == "logistic" else None)
    result = risk.score(SUB, {}, "R-3", datetime.date(2026, 11, 29))
    assert result["model"] == "logistic" and result["fallback"] is True


def test_risk_score_never_changes_the_decision(monkeypatch):
    data, files = samples.load("07_edge_wrong_document")
    with_score = pipeline.create_run(_submission(data), files, source="t", background=False)
    monkeypatch.setattr(risk, "score", lambda *a: None)
    without = pipeline.create_run(_submission(data), files, source="t", background=False)
    status = lambda rid: db.conn().execute("SELECT status, pending_kind FROM runs WHERE id=?", (rid,)).fetchone()  # noqa: E731
    assert tuple(status(with_score)) == tuple(status(without))


def test_high_risk_note_is_info_only():
    note = {"id": "risk_score", "title": "Risk score", "result": "warning", "severity": "info", "reason": "r",
            "request": None}
    assert decide.decide([note])["status"] == "approved"


# ------------------------------------------------------------------ timing

def test_follow_up_uses_the_learned_days():
    created = "2026-11-01T10:00:00+00:00"
    now = datetime.datetime(2026, 11, 29, tzinfo=datetime.timezone.utc)
    vendor = timing.follow_up(created, "vendor_action", now)
    assert vendor["days"] == cards.load_card("follow_up_timing").params["vendor_action"]
    assert vendor["overdue"] is True
    assert timing.follow_up(created, None) is None


# ------------------------------------------------------------------ metrics and drift

def test_metrics():
    assert auc([0.9, 0.8, 0.2, 0.1], [True, True, False, False]) == 1.0
    assert auc([0.1, 0.2], [True, False]) == 0.0
    assert platt(0.2, 1.0, 0.0) == pytest.approx(0.2)
    assert platt(0.3, 0.7, -0.4) < platt(0.6, 0.7, -0.4)  # calibration keeps the order
    assert f1_threshold([(0.9, True), (0.2, False)], steps=range(10, 100, 10), scale=100)[1] == 1.0


def test_drift_labels():
    shares = {"IN": 0.5, "US": 0.5}
    assert drift.psi_shares(shares, ["IN"] * 20 + ["US"] * 20) == pytest.approx(0, abs=1e-6)
    assert drift.drift_label(0.05, 100) == "stable"
    assert drift.drift_label(0.5, 100) == "retrain"
    assert drift.drift_label(0.5, 5) == "not enough data"
