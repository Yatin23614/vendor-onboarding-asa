"""Local OCR failing on a scan (a timeout on a busy server, a crash) must send the page to a person,
never stop the whole run. Seen: two scanned samples ended in 'The process stopped with an error'
when six runs read scans at once and Tesseract hit its 60 s limit."""

import json
import subprocess

import pytest

from app import db, extract, pipeline, samples, scan
from app.main import _submission

SCAN = samples.SAMPLES / "02_happy_germany_scanned" / "bankbestaetigung_scan.pdf"


def timing_out(*args, **kwargs):
    raise subprocess.TimeoutExpired(args[0], kwargs.get("timeout"))


@pytest.fixture
def tesseract_times_out(monkeypatch):
    monkeypatch.setenv("OCR_ENGINE", "tesseract")
    monkeypatch.setattr(scan.shutil, "which", lambda name: "/usr/bin/tesseract")
    monkeypatch.setattr(scan.subprocess, "run", timing_out)


def test_a_timeout_makes_the_page_unreadable(tesseract_times_out):
    result = extract.read_local(SCAN, "")
    assert result["readable"] is False and result["fields"] == {} and result["method"] == "none"
    assert "Tesseract timed out after 60 s" in result["notes"]


def test_the_run_goes_to_a_person_instead_of_stopping(tesseract_times_out):
    data, files = samples.load("02_happy_germany_scanned")
    run_id = pipeline.create_run(_submission(data), files, source="t", background=False)
    row = db.conn().execute("SELECT status, pending_kind, result FROM runs WHERE id = ?", (run_id,)).fetchone()
    assert (row[0], row[1]) == ("pending", "internal_review")
    checks = {c["id"]: c for c in json.loads(row[2])["checks"]}
    assert checks["readable:bank_letter"]["result"] == "review"


def test_a_crashing_engine_is_handled_the_same_way(monkeypatch):
    monkeypatch.setenv("OCR_ENGINE", "tesseract")
    monkeypatch.setattr(scan.shutil, "which", lambda name: "/usr/bin/tesseract")

    def crash(*args, **kwargs):
        raise subprocess.CalledProcessError(1, args[0])

    monkeypatch.setattr(scan.subprocess, "run", crash)
    assert "Tesseract failed (CalledProcessError)" in extract.read_local(SCAN, "")["notes"]


def test_tesseract_uses_one_thread_per_page(monkeypatch):
    """With several runs reading scans at once, Tesseract's default (every core for each page) made them
    fight over the processor until they hit the time limit."""
    seen = {}

    def fake_run(cmd, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(cmd, 0, stdout="level\n")

    monkeypatch.setattr(scan.subprocess, "run", fake_run)
    monkeypatch.setenv("VO_OCR_TIMEOUT", "90")
    scan._tesseract(scan.page_image(SCAN, scan.embedded_jpeg(SCAN)))
    assert seen["env"]["OMP_THREAD_LIMIT"] == "1" and seen["timeout"] == 90.0
