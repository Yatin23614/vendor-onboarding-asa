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
