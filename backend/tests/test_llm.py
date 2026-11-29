import httpx

from app import llm


def client_with(responses):
    calls = []

    def handler(request):
        calls.append(request)
        return responses[min(len(calls) - 1, len(responses) - 1)]

    return llm.LlmClient("https://example.test/v1/", "k", "m", transport=httpx.MockTransport(handler)), calls


def ok(content):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def test_retries_after_rate_limit(monkeypatch):
    monkeypatch.setattr(llm, "RETRY_WAITS", (0, 0))
    client, calls = client_with([httpx.Response(429, headers={"retry-after": "0"}), ok('{"document_type": "invoice"}')])
    assert client.complete_json("s", "u") == {"document_type": "invoice"}
    assert len(calls) == 2


def test_gives_up_and_says_why(monkeypatch):
    monkeypatch.setattr(llm, "RETRY_WAITS", (0, 0))
    client, calls = client_with([httpx.Response(429)])
    assert client.complete_json("s", "u") is None
    assert client.last_error == "HTTP 429" and len(calls) == 3


def test_non_json_answer_is_rejected():
    client, _ = client_with([ok("Sure! Here you go.")])
    assert client.complete_json("s", "u") is None
    assert client.last_error == "no JSON in answer"


def test_images_are_sent_as_data_urls():
    client, calls = client_with([ok('{"a": 1}')])
    client.complete_json("s", "u", images=[b"png-bytes"])
    body = calls[0].read().decode()
    assert "data:image/png;base64," in body
