import json
import re
from pathlib import Path

from app.pet import guard, helpdocs, retrieve

BACKEND = Path(__file__).resolve().parent.parent
BANNED = guard.BANNED  # the one shared list
CASES = json.loads((BACKEND / "evals" / "pet" / "questions.json").read_text())
PAGES = {"company-details", "tax-ids", "bank-details", "documents", "scan-quality", "after-you-send",
         "your-account"}


def test_help_pages_have_no_banned_words():
    for path in (BACKEND / "help").glob("*.md"):
        assert not BANNED.search(path.read_text()), path.name
    assert {c.page for c in helpdocs.chunks()} == PAGES


def test_every_chunk_has_unique_id():
    ids = [c.id for c in helpdocs.chunks()]
    assert len(ids) == len(set(ids)) and len(ids) >= 25
    assert all(re.fullmatch(r"[a-z-]+#[a-z0-9-]+", i) for i in ids)
    known = set(ids)
    for case in CASES:
        assert set(case.get("expected_sources", [])) <= known, case["id"]


def test_eval_set_shape():
    answerable = [c for c in CASES if not c.get("refuse")]
    assert len(answerable) >= 24 and len([c for c in CASES if c.get("refuse")]) >= 6
    assert {s.split("#")[0] for c in answerable for s in c["expected_sources"]} == PAGES


def test_retrieval_hit_rate():
    answerable = [c for c in CASES if not c.get("refuse")]
    hits = sum(any(c_.id in set(case["expected_sources"]) for c_, _ in retrieve.search(case["question"]))
               for case in answerable)
    assert hits / len(answerable) >= 0.85


def test_off_topic_returns_nothing():
    assert retrieve.search("what's the weather in Paris") == []


def test_search_is_deterministic_and_boost_helps():
    a = retrieve.search("how do I scan my bank letter")
    assert a == retrieve.search("how do I scan my bank letter")
    assert len(a) <= 3
    boosted = retrieve.search("what do I need", boost_page="documents")
    assert not boosted or boosted[0][0].page == "documents"


def test_heldout_hit_rate():
    """Questions written by someone who had not seen the pages. A hit: a chunk of the right page is in the top 3."""
    cases = json.loads((BACKEND / "evals" / "pet" / "questions_heldout.json").read_text())
    hits = sum(case["topic"] in {c.page for c, _ in retrieve.search(case["question"])} for case in cases)
    assert hits / len(cases) >= 0.70


def test_long_question_needs_two_matching_words():
    assert retrieve.search("apple banana password") == []


def test_help_does_not_claim_only_the_vendor_sees_submissions():
    from app.pet import helpdocs

    chunk = next(c for c in helpdocs.chunks() if c.id == "your-account#who-can-see-my-submissions")
    assert "Only you and the procurement team." in chunk.text
    assert "Only you." not in chunk.text
