"""The reading-prompt test set (scripts/eval_extract.py, evals/extract/). These run offline; the live
run against the LLM is `python -m scripts.eval_extract run`."""

import json
from pathlib import Path

from scripts import eval_extract as ev

FIXTURE = Path(__file__).parent / "fixtures" / "llm_answers.json"


def test_the_test_set_matches_the_documents_it_describes():
    """Changing a sample or a held-out page without rebuilding would score answers against the wrong file."""
    stale = [c["id"] for c in ev.load() if ev._sha((ev.BACKEND / c["path"]).read_bytes()) != c["sha256"]]
    assert not stale, f"rebuild with `python -m scripts.eval_extract build`, then re-run the baseline: {stale}"


def test_the_recorded_answers_read_every_readable_sample_right():
    cases = [c for c in ev.load() if not c["id"].startswith("heldout/")]
    report = ev.score(cases, json.loads(FIXTURE.read_text()), "recorded")
    wrong = [f"{r['id']}: {r['problems']}" for r in report["cases"] if not r["unreadable"] and not r["pass"]]
    assert not wrong
    assert report["summary"]["readable_passed"] == report["summary"]["readable_cases"] == 31


def test_a_guess_on_an_unreadable_page_counts_and_a_lost_field_blocks_the_change():
    cases = [{"id": "letter", "sha256": "a", "kind": "text", "unreadable": False, "expected_type": "bank_letter",
              "expected_fields": {"iban": "DE71 2009 9071 0628 4419 07", "letter_date": "2026-10-20"}},
             {"id": "photo", "sha256": "b", "kind": "photo", "unreadable": True, "expected_type": "bank_letter",
              "expected_fields": {"account_number": "6512783390"}}]
    base = ev.score(cases, {"a": {"detected_type": "bank_letter",
                                  "fields": {"iban": "DE71200990710628441907", "letter_date": "20.10.2026"}},
                            "b": {"detected_type": "bank_letter", "fields": {}}})
    assert base["summary"]["readable_passed"] == 1  # spacing and date format differences still count as right
    assert base["summary"]["unreadable_left_empty"] == 1

    worse = ev.score(cases, {"a:some-model": {"detected_type": "bank_letter", "fields": {"letter_date": "2026-10-20"}},
                             "b:some-model": {"detected_type": "bank_letter", "fields": {"account_number": "6512783399"}}})
    assert worse["summary"]["fields_missed"] == 1 and worse["summary"]["values_guessed"] == 1
    reasons = ev.gate(worse, base)
    assert any("now read wrong: letter" in r for r in reasons)
    assert any("more values guessed" in r for r in reasons)
    assert ev.gate(base, base) == []
