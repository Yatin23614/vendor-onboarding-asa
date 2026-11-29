"""The LLM answer cache is a database table (ADR-0003), safe when several runs or servers save at once."""

import json
import threading

from app import db, extract


def reading(n):
    return {"detected_type": "bank_letter", "fields": {"account_number": str(n)}, "method": "llm_text",
            "readable": True, "notes": ""}


def test_runs_saving_at_the_same_time_lose_nothing():
    """The old JSON file was read and rewritten whole on every save: two servers at once could wipe each other's answers."""
    errors = []

    def save(start):
        try:
            for n in range(start, start + 25):
                extract._cache_put(f"doc{n}:m:p1", reading(n))
        except Exception as error:  # e.g. "database is locked": a thread's failure must fail the test
            errors.append(error)

    threads = [threading.Thread(target=save, args=(start,)) for start in (0, 25, 50, 75)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    stored = extract.stored_answers()
    assert len(stored) == 100
    assert all(extract._cache_get(f"doc{n}:m:p1")["fields"]["account_number"] == str(n) for n in range(100))


def test_the_first_answer_for_a_document_is_kept():
    """A key is written once, so a document's reading never changes under a run that already used it."""
    extract._cache_put("doc:m:p1", reading(1))
    extract._cache_put("doc:m:p1", reading(2))
    assert extract._cache_get("doc:m:p1")["fields"]["account_number"] == "1"
    assert extract.store_answers({"doc:m:p1": reading(3), "other:m:p1": reading(4)}) == 1


def test_an_old_cache_file_is_imported_once_without_replacing_anything():
    """The Docker image seeds the recorded sample answers this way, and an old install keeps its answers."""
    extract._cache_put("doc:m:p1", reading(1))
    (db.VAR / extract.LEGACY_CACHE).write_text(json.dumps({"doc:m:p1": reading(9), "old:m:p1": reading(2)}))
    assert extract._cache_get("old:m:p1")["fields"]["account_number"] == "2"
    assert extract._cache_get("doc:m:p1")["fields"]["account_number"] == "1"
    assert db.conn().execute("SELECT COUNT(*) FROM extraction_cache").fetchone()[0] == 2
