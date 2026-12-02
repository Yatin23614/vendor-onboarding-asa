"""How the app's responses travel: compressed, cached where safe, the live stream never held back."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import pipeline, samples
from app.main import BuildFiles, _submission, app
from app.security import CSP, SecurityHeaders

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


def test_security_headers_on_pages_and_api(monkeypatch):
    monkeypatch.setenv("VO_COOKIE_SECURE", "1")
    for path in ("/", "/api/health"):
        headers = client.get(path).headers
        assert headers["content-security-policy"] == CSP
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["referrer-policy"] == "same-origin"
        assert headers["x-frame-options"] == "DENY"
        assert headers["strict-transport-security"] == "max-age=31536000"
        assert "camera=()" in headers["permissions-policy"] and "geolocation=()" in headers["permissions-policy"]
        assert headers["cross-origin-opener-policy"] == "same-origin"


def test_no_hsts_over_plain_http(monkeypatch):
    monkeypatch.setenv("VO_COOKIE_SECURE", "0")
    assert "strict-transport-security" not in client.get("/api/health").headers


def test_api_answers_are_not_cached():
    assert client.get("/api/health").headers["cache-control"] == "no-store"
    assert client.get("/api/models").headers["cache-control"] == "no-store"
    # Pages keep their own caching rules; no-store is only for API answers.
    assert client.get("/").headers.get("cache-control") != "no-store"


def test_no_store_wins_when_a_route_sets_its_own_cache_control():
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


def test_unknown_api_path_still_gets_headers():
    response = client.get("/api/does-not-exist")
    assert response.status_code in (401, 404)
    assert response.headers["content-security-policy"] == CSP
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"


def test_a_crash_answers_500_with_security_headers_and_no_details():
    site = FastAPI()

    @site.get("/api/boom")
    def boom():
        raise RuntimeError("secret detail")

    site.add_middleware(SecurityHeaders)
    response = TestClient(site, raise_server_exceptions=False).get("/api/boom")
    assert response.status_code == 500
    assert response.json() == {"detail": "Something went wrong"}
    assert "secret detail" not in response.text
    assert response.headers["content-security-policy"] == CSP
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"


def test_the_app_requirements_ship_no_test_tools():
    """The Docker image installs requirements.txt; pytest and friends live in requirements-dev.txt (security L6)."""
    from pathlib import Path

    here = Path(__file__).resolve().parents[1]
    app_reqs = (here / "requirements.txt").read_text().lower()
    assert "pytest" not in app_reqs
    assert "pytest==" in (here / "requirements-dev.txt").read_text()
    assert "requirements-dev" not in (here.parent / "Dockerfile").read_text()


def test_styles_come_only_from_our_own_files():
    """Security L3: no 'unsafe-inline' for styles (or anything else), so injected markup can't restyle the page."""
    assert "'unsafe-inline'" not in CSP and "'unsafe-eval'" not in CSP
    directives = dict(part.strip().split(" ", 1) for part in CSP.split(";"))
    assert directives["style-src"] == "'self'" and directives["default-src"] == "'self'"
    assert client.get("/").headers["content-security-policy"] == CSP


def test_the_page_shell_has_no_inline_style_or_script():
    """Under style-src 'self' a <style> tag or a style="..." attribute in index.html would be refused. The source
    shell is checked always; the built one too when it exists."""
    import re
    from pathlib import Path

    frontend = Path(__file__).resolve().parents[2] / "frontend"
    for html in (frontend / "index.html", frontend / "dist" / "index.html"):
        if not html.exists():
            continue
        text = html.read_text()
        assert not re.search(r"<style\b|\sstyle\s*=", text, re.I), html
        assert all(re.search(r"\bsrc=", tag) for tag in re.findall(r"<script\b[^>]*>", text, re.I)), html
