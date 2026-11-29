"""The prompt version in the answer cache, and the record of every LLM call (/api/llm)."""

import httpx
from fastapi.testclient import TestClient

from app import db, extract, llm, samples
from app.main import app

DOC = samples.SAMPLES / "01_happy_india" / "bank_confirmation.pdf"
ANSWER = '{"document_type": "bank_letter", "fields": {"ifsc": "SFHB0000123"}, "notes": ""}'


def answering(responses, model="test-model"):
    calls = []

    def handler(request):
        calls.append(request)
        return responses[min(len(calls) - 1, len(responses) - 1)]

    return llm.LlmClient("https://example.test/v1/", "k", model, transport=httpx.MockTransport(handler)), calls


def ok(content=ANSWER, prompt_tokens=812, completion_tokens=64):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}],
                                     "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens}})


def use(monkeypatch, client):
    monkeypatch.setattr(extract.llm, "client_from_env", lambda: client)


def test_a_changed_prompt_reads_the_document_again(monkeypatch):
    """Without the prompt in the cache key, a better prompt would never be used on documents seen before."""
    client, calls = answering([ok()])
    use(monkeypatch, client)
    text = extract.pdf_text(DOC)
    assert extract._ask_llm(DOC, "bank_letter", text)["cached"] is False
    assert extract._ask_llm(DOC, "bank_letter", text)["cached"] is True  # same prompt: served from the cache
    assert len(calls) == 1

    monkeypatch.setattr(extract, "SYSTEM", extract.SYSTEM + " Also read the branch.")
    assert extract._ask_llm(DOC, "bank_letter", text)["cached"] is False
    assert len(calls) == 2


def test_the_recorded_answers_belong_to_the_current_prompt():
    """tests/fixtures/llm_answers.json is what the demo serves; every key must carry today's prompt version."""
    import json
    from pathlib import Path

    keys = json.loads((Path(__file__).parent / "fixtures" / "llm_answers.json").read_text())
    assert keys and all(k.endswith(f":p{extract.prompt_version()}") for k in keys)


def test_every_call_is_recorded_with_its_time_outcome_and_tokens(monkeypatch):
    monkeypatch.setattr(llm, "RETRY_WAITS", (0, 0))
    client, _ = answering([httpx.Response(429, headers={"retry-after": "0"}), ok()])
    use(monkeypatch, client)
    extract._ask_llm(DOC, "bank_letter", extract.pdf_text(DOC))
    row = dict(db.conn().execute("SELECT * FROM llm_calls").fetchone())
    assert row["outcome"] == "ok" and row["attempts"] == 2 and row["method"] == "llm_text"
    assert (row["prompt_tokens"], row["completion_tokens"]) == (812, 64)
    assert row["model"] == "test-model" and row["prompt_version"] == extract.prompt_version()
    assert row["document_sha256"] == extract.sha256(DOC)


def test_failures_are_named_so_they_can_be_counted(monkeypatch):
    monkeypatch.setattr(llm, "RETRY_WAITS", (0, 0))
    for response, outcome in ((httpx.Response(429), "rate_limited"), (httpx.Response(503), "server_error"),
                              (httpx.Response(401), "client_error"), (ok("no json here"), "bad_answer"),
                              (ok('{"document_type": "poem"}'), "unusable")):
        client, _ = answering([response])
        use(monkeypatch, client)
        assert extract._ask_llm(DOC, "bank_letter", "some text") is None
        assert db.conn().execute("SELECT outcome FROM llm_calls ORDER BY id DESC").fetchone()[0] == outcome


def test_an_outage_shows_on_the_health_page(monkeypatch):
    """A failed call is quiet for the vendor (the local reader takes over); /api/llm is where it shows."""
    api = TestClient(app)
    assert api.get("/api/llm").json()["status"] == "no calls yet"

    monkeypatch.setattr(llm, "RETRY_WAITS", (0, 0))
    good, _ = answering([ok()])
    good.complete_json("s", "u")  # fills good.last_call with one successful call's numbers
    for n in range(17):
        extract._record_call(good, "llm_text", f"doc{n}", True)
    health = api.get("/api/llm").json()
    assert health["status"] == "healthy" and health["calls"] == 17 and health["failure_rate"] == 0
    assert health["tokens_per_call"] == {"in": 812, "out": 64}
    assert health["cost"] is None  # no price set: never guessed

    down, _ = answering([httpx.Response(503)])
    use(monkeypatch, down)
    for n in range(10):
        extract._ask_llm(samples.SAMPLES / "05_edge_borrowed_gstin" / "cancelled_cheque.pdf", "bank_letter", "t")
    health = api.get("/api/llm").json()
    assert health["status"] == "failing"  # 10 of the latest 20 calls failed
    assert health["failures_by_outcome"] == {"server_error": 10}
    assert health["last_failure"]["outcome"] == "server_error"

    monkeypatch.setenv("VO_LLM_PRICE_IN_PER_MTOK", "0.10")
    monkeypatch.setenv("VO_LLM_PRICE_OUT_PER_MTOK", "0.40")
    health = api.get("/api/llm").json()
    assert health["cost"] == round(17 * (812 * 0.10 + 64 * 0.40) / 1e6, 4)
    assert health["cost_per_call"] == round((812 * 0.10 + 64 * 0.40) / 1e6, 6)
