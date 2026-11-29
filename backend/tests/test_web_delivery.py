"""How the app's responses travel: compressed, cached where safe, the live stream never held back."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import pipeline, samples
from app.main import BuildFiles, _submission, app

client = TestClient(app)


def test_large_responses_are_compressed():
    response = client.get("/api/models", headers={"Accept-Encoding": "gzip"})
    assert response.headers.get("content-encoding") == "gzip"
    assert response.json()  # still the same JSON once unpacked


def test_the_live_run_stream_is_not_compressed():
    """Compression buffers output; the run view's events must arrive the moment they happen."""
    data, files = samples.load("01_happy_india")
    run_id = pipeline.create_run(_submission(data), files, source="t", background=False)
    with client.stream("GET", f"/api/runs/{run_id}/events", headers={"Accept-Encoding": "gzip"}) as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        assert "content-encoding" not in response.headers
        assert any(line.startswith("data:") for line in response.iter_lines())


def test_build_files_are_kept_by_browsers_for_a_year(tmp_path):
    (tmp_path / "index-abc123.js").write_text("console.log(1)")
    site = FastAPI()
    site.mount("/assets", BuildFiles(directory=tmp_path), name="assets")
    response = TestClient(site).get("/assets/index-abc123.js")
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert "cache-control" not in TestClient(site).get("/assets/missing.js").headers  # a 404 isn't cached


CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
       "frame-ancestors 'none'; base-uri 'self'; form-action 'self'")


def test_security_headers_on_pages_and_api(monkeypatch):
    monkeypatch.setenv("VO_COOKIE_SECURE", "1")
    for path in ("/", "/api/health"):
        headers = client.get(path).headers
        assert headers["content-security-policy"] == CSP
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["referrer-policy"] == "same-origin"
        assert headers["x-frame-options"] == "DENY"
        assert headers["strict-transport-security"] == "max-age=31536000"


def test_no_hsts_over_plain_http(monkeypatch):
    monkeypatch.setenv("VO_COOKIE_SECURE", "0")
    assert "strict-transport-security" not in client.get("/api/health").headers


def test_api_answers_are_not_cached():
    assert client.get("/api/health").headers["cache-control"] == "no-store"
    assert client.get("/api/models").headers["cache-control"] == "no-store"
    # Pages keep their own caching rules; no-store is only for API answers.
    assert client.get("/").headers.get("cache-control") != "no-store"


def test_no_store_wins_when_a_route_sets_its_own_cache_control():
    from app.security import SecurityHeaders

    site = FastAPI()

    @site.get("/api/x")
    def x():
        from fastapi.responses import JSONResponse
        return JSONResponse({}, headers={"Cache-Control": "public, max-age=60"})

    site.add_middleware(SecurityHeaders)
    assert TestClient(site).get("/api/x").headers.get_list("cache-control") == ["no-store"]


def test_live_stream_still_streams_with_security_headers():
    data, files = samples.load("01_happy_india")
    run_id = pipeline.create_run(_submission(data), files, source="t", background=False)
    with client.stream("GET", f"/api/runs/{run_id}/events") as response:
        assert response.headers["content-security-policy"] == CSP
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["content-type"].startswith("text/event-stream")
        assert any(line.startswith("data:") for line in response.iter_lines())
