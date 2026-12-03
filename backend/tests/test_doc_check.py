"""The live document check (ADR-0008): advisory, local-only, never stored, and vendor-safe."""

import itertools
import json
import os
import tempfile
from pathlib import Path

import pytest

from app import db, doccheck, files, portal, samples, scan
from app.pet.guard import BANNED
from tests.test_permissions import _settle

SAMPLES = Path(__file__).resolve().parents[1] / "samples"
URL = "/api/portal/documents/check"
OK = {"status": "ok", "reasons": []}
needs_ocr = pytest.mark.skipif(scan.ocr_engine() is None, reason="no OCR engine installed")
# Words that would hint at a check a vendor must not learn about, beyond Pip's BANNED list.
INTERNAL = BANNED.pattern + r"|duplicate|edit|tamper|alter|pasted|ela\b|score|risk|match|another vendor|watch"


def sample(name: str, file: str) -> bytes:
    return (SAMPLES / name / file).read_bytes()


def check(client, doc_type: str, content: bytes, filename: str = "x.pdf", kind: str = "application/pdf"):
    return client.post(URL, data={"doc_type": doc_type}, files={"file": (filename, content, kind)})


@pytest.fixture
def vendor(as_role):
    return as_role("vendor")


# ------------------------------------------------------------------ one test per result class

def test_a_good_document_is_ok(vendor):
    response = check(vendor, "tax_certificate", sample("01_happy_india", "gst_certificate.pdf"))
    assert response.status_code == 200 and response.json() == OK


def test_a_blurry_photo_could_not_be_read(vendor):
    body = check(vendor, "bank_letter", sample("09_edge_blurry_photo", "cheque_photo.pdf")).json()
    assert body["status"] == "could_not_read"
    assert [r["code"] for r in body["reasons"]] == ["blurry_or_dark"]


def test_the_wrong_kind_of_document_needs_attention(vendor):
    body = check(vendor, "bank_letter", sample("07_edge_wrong_document", "bank_proof.pdf")).json()
    assert body["status"] == "needs_attention" and [r["code"] for r in body["reasons"]] == ["wrong_type"]
    assert body["reasons"][0]["text"].startswith("We couldn't tell that this is a bank letter or cancelled cheque")


def test_a_good_document_in_the_wrong_slot_needs_attention(vendor):
    body = check(vendor, "insurance_certificate", sample("01_happy_india", "gst_certificate.pdf")).json()
    assert body["status"] == "needs_attention" and body["reasons"][0]["code"] == "wrong_type"
    assert body["reasons"][0]["text"] == ("This looks like a GST registration certificate, but you attached it as "
                                          "the liability insurance certificate. Please attach the liability "
                                          "insurance certificate here.")


def test_the_answer_names_the_documents_of_the_vendors_country(vendor):
    """ADR-0011: the same file, checked for a German form, is named with Germany's document names."""
    pdf = sample("01_happy_india", "gst_certificate.pdf")
    response = vendor.post("/api/portal/documents/check", data={"doc_type": "insurance_certificate", "country": "DE"},
                           files={"file": ("doc.pdf", pdf, "application/pdf")})
    text = response.json()["reasons"][0]["text"]
    assert text == ("This looks like a VAT ID confirmation letter, but you attached it as the liability insurance "
                    "certificate (Betriebshaftpflicht). Please attach the liability insurance certificate "
                    "(Betriebshaftpflicht) here.")
    for country in ("XX", "in"):
        bad = vendor.post("/api/portal/documents/check", data={"doc_type": "bank_letter", "country": country},
                          files={"file": ("doc.pdf", pdf, "application/pdf")})
        assert bad.status_code == 422 and bad.json()["detail"] == "Choose the country your company is registered in."


def test_a_scan_nothing_can_read_could_not_be_read(vendor, monkeypatch):
    monkeypatch.setenv("OCR_ENGINE", "off")  # no OCR (an env var: the check runs in a child process)
    body = check(vendor, "bank_letter", sample("02_happy_india_scanned", "bank_letter_scan.pdf")).json()
    assert body == doccheck.answer("could_not_read", ["cant_read_text"])


def test_a_broken_pdf_could_not_be_read_and_nothing_leaks_into_the_log(vendor, caplog):
    body = check(vendor, "tax_certificate", b"%PDF-1.4 secret-name.pdf garbage").json()
    assert body == doccheck.answer("could_not_read", ["cant_read_text"])
    assert "secret-name" not in caplog.text


def test_expired_insurance_needs_attention(vendor, monkeypatch):
    monkeypatch.setenv("VO_TODAY", "2027-07-15")  # the sample policy ends 2027-06-30
    body = check(vendor, "insurance_certificate", sample("01_happy_india", "insurance_certificate.pdf")).json()
    assert body == doccheck.answer("needs_attention", ["looks_expired"], {"chosen": "insurance_certificate"})
    assert "insurance certificate looks out of date" in body["reasons"][0]["text"]


def test_an_old_bank_letter_looks_expired(vendor, monkeypatch):
    monkeypatch.setenv("VO_TODAY", "2028-01-01")  # the letter is dated 2026-11-03: more than 365 days before
    body = check(vendor, "bank_letter", sample("01_happy_india", "bank_confirmation.pdf")).json()
    assert body == doccheck.answer("needs_attention", ["looks_expired"], {"chosen": "bank_letter"})
    assert "more than 12 months old" in body["reasons"][0]["text"]


def test_a_bank_letter_dated_in_the_future_says_nothing(vendor, monkeypatch):
    # The full checks treat that as "possibly altered", which is not for the vendor: the answer is a plain ok.
    monkeypatch.setenv("VO_TODAY", "2026-01-01")
    assert check(vendor, "bank_letter", sample("01_happy_india", "bank_confirmation.pdf")).json() == OK


def test_missing_details_suggest_a_missing_page(tmp_path, monkeypatch):
    from app import extract

    monkeypatch.setattr(extract, "read_local", lambda path, text: {
        "detected_type": "bank_letter", "readable": True, "fields": {"bank_name": "A Bank"}})
    path = tmp_path / "d.pdf"
    path.write_bytes(sample("01_happy_india", "bank_confirmation.pdf"))
    body = doccheck.check(path, "bank_letter")
    assert body["status"] == "needs_attention"
    assert body["reasons"][0]["text"] == (
        "We couldn't find the account holder's name, the date of the letter and the account number on this "
        "document. A page may be missing, or the scan may be cut off.")


def test_a_file_the_reader_cannot_place_says_so_without_naming_a_type(tmp_path, monkeypatch):
    from app import extract

    monkeypatch.setattr(extract, "read_local", lambda path, text: {
        "detected_type": "unknown", "readable": True, "fields": {"legal_name": "X"}})
    path = tmp_path / "d.pdf"
    path.write_bytes(sample("01_happy_india", "bank_confirmation.pdf"))
    text = doccheck.check(path, "tax_certificate")["reasons"][0]["text"]
    assert text.startswith("We couldn't tell that this is a GST registration certificate")


def test_a_forged_detail_from_the_child_becomes_could_not_read():
    bad = {"status": "needs_attention", "codes": ["wrong_type"], "detail": {"chosen": "bank_letter", "found": "../../etc/passwd"}}
    assert doccheck._rebuilt(bad) == doccheck.answer("could_not_read", ["cant_read_text"])
    extra = {"status": "needs_attention", "codes": ["page_missing"], "detail": {"missing": ["secret"]}}
    assert doccheck._rebuilt(extra) == doccheck.answer("could_not_read", ["cant_read_text"])


# ------------------------------------------------------------------ nothing internal reaches the vendor

@pytest.mark.parametrize("name,file,doc_type", [
    ("05_edge_borrowed_gstin", "gst_certificate.pdf", "tax_certificate"),
    ("06_edge_shared_bank_account", "bank_letter.pdf", "bank_letter"),
    pytest.param("08_edge_edited_scan", "bank_letter_scan.pdf", "bank_letter", marks=needs_ocr),
])
def test_documents_that_trouble_the_full_checks_answer_a_plain_ok(vendor, name, file, doc_type):
    """An edited scan, someone else's GSTIN, a shared account: the answer is byte for byte a clean one's."""
    response = check(vendor, doc_type, sample(name, file))
    assert response.json() == OK
    assert response.content == check(vendor, "tax_certificate",
                                     sample("01_happy_india", "gst_certificate.pdf")).content


def test_no_reason_can_carry_an_internal_or_banned_word():
    import re

    internal = re.compile(INTERNAL, re.I)
    assert set(doccheck.STATUSES) == {"ok", "needs_attention", "could_not_read"}
    for size in range(len(doccheck.REASONS) + 1):
        for codes in itertools.combinations(doccheck.REASONS, size):
            for status in doccheck.STATUSES:
                body = doccheck.answer(status, list(codes))
                text = json.dumps(body)
                assert not BANNED.search(text) and not internal.search(text), text
                assert set(body) == {"status", "reasons"}
                assert all(set(r) == {"code", "text"} for r in body["reasons"])


def test_every_filled_sentence_is_vendor_safe():
    import re

    internal = re.compile(INTERNAL, re.I)
    from app.schema import DOC_LABELS

    texts = []
    for chosen in DOC_LABELS:
        texts.append(doccheck._text("looks_expired", {"chosen": chosen}))
        texts.append(doccheck._text("wrong_type", {"chosen": chosen}))
        for found in DOC_LABELS:
            texts.append(doccheck._text("wrong_type", {"chosen": chosen, "found": found}))
        for size in range(1, len(doccheck.FIELD_WORDS) + 1):
            for missing in itertools.combinations(doccheck.FIELD_WORDS, size):
                texts.append(doccheck._text("page_missing", {"chosen": chosen, "missing": list(missing)}))
    assert texts
    for text in texts:
        assert not BANNED.search(text) and not internal.search(text), text


def test_the_answer_never_names_the_file_or_what_was_read(vendor):
    body = check(vendor, "bank_letter", sample("01_happy_india", "bank_confirmation.pdf"),
                 filename="../../SECRET-name.pdf").text
    for leaked in ("SECRET", "50200041873365", "BRIGHTLINE", "SFHB", "bank_letter\""):
        assert leaked.lower() not in body.lower()


# ------------------------------------------------------------------ format, size, limits, access

def test_an_image_is_the_wrong_format(vendor):
    body = check(vendor, "bank_letter", b"\x89PNG\r\n\x1a\n" + b"0" * 100, "cheque.png", "image/png").json()
    assert body == doccheck.answer("could_not_read", ["wrong_format"])


def test_a_file_over_10_mb_is_too_big(vendor):
    body = check(vendor, "bank_letter", b"%PDF" + b"0" * (10 * 1024 * 1024)).json()
    assert body == doccheck.answer("could_not_read", ["too_big"])


def test_a_request_over_11_mb_is_refused_before_it_is_read(vendor):
    response = check(vendor, "bank_letter", b"%PDF" + b"0" * (11 * 1024 * 1024 + 10))
    assert response.status_code == 413


def test_the_slot_must_be_a_known_document(vendor):
    for doc_type in ("", "passport", "../x"):
        response = check(vendor, doc_type, sample("01_happy_india", "gst_certificate.pdf"))
        assert response.status_code == 422
    assert vendor.post(URL, data={"doc_type": "bank_letter"}).status_code == 422  # no file


def test_thirty_checks_an_hour_then_a_plain_429(frozen_clock, as_role):
    vendor = as_role("vendor")  # signed in after the clock froze
    for _ in range(portal.CHECKS_PER_HOUR):
        assert vendor.post(URL, data={"doc_type": "nope"}).status_code == 422  # every try counts
    response = check(vendor, "tax_certificate", sample("01_happy_india", "gst_certificate.pdf"))
    assert response.status_code == 429 and "still send your form" in response.json()["detail"]
    frozen_clock.advance(hours=1, seconds=1)
    assert check(vendor, "tax_certificate", sample("01_happy_india", "gst_certificate.pdf")).json() == OK


def test_one_vendor_can_run_only_two_checks_at_once(vendor):
    from app import auth

    user_id = auth.find_user("vendor@example.test")["id"]
    portal._check_running[user_id] = portal.CHECKS_AT_ONCE_PER_USER
    response = check(vendor, "tax_certificate", sample("01_happy_india", "gst_certificate.pdf"))
    assert response.status_code == 429
    portal._check_running.pop(user_id)
    assert check(vendor, "tax_certificate", sample("01_happy_india", "gst_certificate.pdf")).status_code == 200


def test_a_queued_check_reads_no_body_until_it_has_a_slot(vendor, monkeypatch):
    """M2: the file is read only once a slot is free, so vendors waiting in line hold no uploads in memory."""
    from starlette.requests import Request

    async def refused():
        from fastapi import HTTPException

        raise HTTPException(429, portal.CHECK_BUSY)

    def no_body(*_a, **_k):
        raise AssertionError("the body was read before a slot was free")

    monkeypatch.setattr(portal, "_take_slot", refused)
    monkeypatch.setattr(Request, "form", no_body)
    assert check(vendor, "tax_certificate", sample("01_happy_india", "gst_certificate.pdf")).status_code == 429


def test_a_busy_server_answers_429_after_a_short_wait(vendor, monkeypatch):
    """Waiting for a slot happens on the event loop: no worker thread is held while a check only queues."""
    monkeypatch.setattr(portal, "SLOT_WAIT_SECONDS", 0.01)
    for _ in range(portal.CHECKS_AT_ONCE):
        portal._check_slots.acquire()
    try:
        response = check(vendor, "tax_certificate", sample("01_happy_india", "gst_certificate.pdf"))
        assert response.status_code == 429
    finally:
        for _ in range(portal.CHECKS_AT_ONCE):
            portal._check_slots.release()


def test_staff_and_strangers_are_refused(as_role, api):
    content = sample("01_happy_india", "gst_certificate.pdf")
    for role in ("viewer", "reviewer", "admin"):
        assert check(as_role(role), "tax_certificate", content).status_code == 403
    assert check(api, "tax_certificate", content).status_code == 401


def test_without_the_csrf_header_it_is_refused(vendor):
    vendor.headers.pop("X-CSRF-Token")
    assert check(vendor, "tax_certificate", sample("01_happy_india", "gst_certificate.pdf")).status_code == 403


# ------------------------------------------------------------------ nothing is kept

def _everything_stored() -> dict:
    c = db.conn()
    if db.url():
        tables = [r[0] for r in c.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")]
    else:
        tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    counts = {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
    store = files.store()
    root = getattr(store, "root", None)
    listing = sorted(str(p) for p in Path(root).rglob("*")) if root and Path(root).exists() else None
    return {"rows": counts, "files": listing}


def test_nothing_is_written_anywhere(vendor, monkeypatch):
    def refuse(*_a, **_k):
        raise AssertionError("the live check wrote to the file store")

    monkeypatch.setattr(type(files.store()), "put", refuse)
    vendor.get("/api/portal/draft")  # whatever the first read creates, before the snapshot
    before = _everything_stored()
    temp_before = {p for p in os.listdir(tempfile.gettempdir()) if p.startswith("vo-check-")}
    for doc_type, name, file in (("tax_certificate", "01_happy_india", "gst_certificate.pdf"),
                                 ("bank_letter", "09_edge_blurry_photo", "cheque_photo.pdf"),
                                 ("bank_letter", "02_happy_india_scanned", "bank_letter_scan.pdf"),
                                 ("bank_letter", "08_edge_edited_scan", "bank_letter_scan.pdf")):
        assert check(vendor, doc_type, sample(name, file)).status_code == 200
    assert _everything_stored() == before
    assert {p for p in os.listdir(tempfile.gettempdir()) if p.startswith("vo-check-")} == temp_before
    assert vendor.get("/api/portal/draft").json()["data"] is None


# ------------------------------------------------------------------ the final run decides, from the file

def _send(client, name: str, extra: dict | None = None, drop: tuple = ()):
    data, docs = samples.load(name)
    data.update(extra or {})
    return client.post("/api/portal/runs", data={"submission": json.dumps(data)},
                       files={k: (f, c, "application/pdf") for k, (f, c) in docs.items() if k not in drop})


def _result(run_id: str) -> dict:
    row = db.conn().execute("SELECT status, pending_kind, result FROM runs WHERE id = ?", (run_id,)).fetchone()
    return {"status": row["status"], "pending_kind": row["pending_kind"], **db.loads(row["result"])}


def test_a_forged_ok_changes_nothing(vendor):
    """The vendor can't claim a check passed: the server reads the file again and the blurry cheque is still
    asked for again."""
    plain = _send(vendor, "09_edge_blurry_photo")
    _settle()
    forged = _send(vendor, "09_edge_blurry_photo", {"live_check": {"bank_letter": "ok"},
                                                    "checks": [{"id": "scan_quality:bank_letter", "result": "passed"}]})
    _settle()
    assert plain.status_code == forged.status_code == 201
    first, second = _result(plain.json()["run_id"]), _result(forged.json()["run_id"])
    rows = {c["id"]: c["result"] for c in second["checks"]}
    assert rows["scan_quality:bank_letter"] == "failed"
    assert (first["status"], first["pending_kind"]) == (second["status"], second["pending_kind"]) == (
        "pending", "vendor_action")


def test_asking_for_a_person_adds_a_review_row_never_a_blocker(vendor):
    note = "The stamp is faint  but this is our\ncurrent certificate."
    response = _send(vendor, "01_happy_india", {"document_reviews": {
        "tax_certificate": {"review_requested": True, "note": note}}})
    assert response.status_code == 201, response.text
    _settle()
    result = _result(response.json()["run_id"])
    assert (result["status"], result["pending_kind"]) == ("pending", "internal_review")
    row = next(c for c in result["checks"] if c["id"] == "vendor_asked_review:tax_certificate")
    assert row["result"] == "review" and row["severity"] != "blocker"
    # M3: the reason is our words only; the vendor's note is kept apart, tidied, in the evidence.
    assert row["evidence"]["note"] == "The stamp is faint but this is our current certificate."
    assert "stamp" not in row["reason"] and "own words" in row["reason"]
    assert not result["decision"]["blockers"]
    # Every other check still ran on the file itself.
    assert {"doc_type:tax_certificate", "doc_type:bank_letter"} <= {c["id"] for c in result["checks"]}
    detail = vendor.get(f"/api/portal/runs/{response.json()['run_id']}").json()
    assert detail["status_word"] == "Being checked" and "stamp" not in json.dumps(detail)


def test_a_request_for_a_slot_with_no_file_is_ignored(vendor):
    response = _send(vendor, "01_happy_india", {"document_reviews": {
        "incorporation_certificate": {"review_requested": True}}}, drop=("incorporation_certificate",))
    _settle()
    result = _result(response.json()["run_id"])
    assert not any(c["id"].startswith("vendor_asked_review") for c in result["checks"])


def test_without_a_request_the_run_is_unchanged(vendor):
    response = _send(vendor, "01_happy_india", {"document_reviews": {"tax_certificate": {"review_requested": False}}})
    _settle()
    assert _result(response.json()["run_id"])["status"] == "approved"


@pytest.mark.parametrize("bad", [
    {"tax_certificate": {"review_requested": "true"}},
    {"tax_certificate": {"review_requested": 1}},
    {"tax_certificate": {"review_requested": True, "skip_checks": True}},
    {"passport": {"review_requested": True}},
    {"tax_certificate": {"review_requested": True, "note": "x" * 301}},
    {"tax_certificate": True},
])
def test_the_request_is_strict(vendor, bad):
    response = _send(vendor, "01_happy_india", {"document_reviews": bad})
    assert response.status_code == 422, response.text
    assert "x" * 50 not in response.text  # the error never repeats what was sent


def test_a_draft_never_keeps_a_review_request(vendor):
    data = {"company": {"legal_name": "Draft Co"}, "document_reviews": {"bank_letter": {"review_requested": True}}}
    assert vendor.put("/api/portal/draft", json={"data": data}).status_code == 200
    assert "document_reviews" not in vendor.get("/api/portal/draft").json()["data"]


def test_a_new_file_in_a_correction_drops_the_old_request():
    """Staff resubmit (the same intake.correction as the vendor's): the replaced file loses its request; a
    request on a file that carries over stays."""
    from tests.test_api import client as api, wait

    data, docs = samples.load("01_happy_india")
    data["document_reviews"] = {"tax_certificate": {"review_requested": True},
                                "bank_letter": {"review_requested": True, "note": "old"}}
    upload = {k: (f, c, "application/pdf") for k, (f, c) in docs.items()}
    first = api.post("/api/runs", data={"submission": json.dumps(data)}, files=upload).json()["run_id"]
    assert wait(first)["pending_kind"] == "internal_review"
    f, c = docs["bank_letter"]
    second = api.post(f"/api/runs/{first}/resubmit", data={"submission": "{}"},
                      files={"bank_letter": (f, c, "application/pdf")})
    assert second.status_code in (200, 201), second.text
    run = wait(second.json()["run_id"])
    ids = {c["id"] for c in run["result"]["checks"]}
    assert "vendor_asked_review:tax_certificate" in ids and "vendor_asked_review:bank_letter" not in ids


# ------------------------------------------------------------------ bounded: pages, time, memory (I1)

def _pages(n: int) -> bytes:
    import io

    import pypdfium2

    pdf = pypdfium2.PdfDocument.new()
    for _ in range(n):
        pdf.new_page(612, 792)
    buf = io.BytesIO()
    pdf.save(buf)
    return buf.getvalue()


def _bomb(megabytes: int) -> bytes:
    """A one-page PDF whose content stream inflates to `megabytes` MB of spaces (compressed about 1000:1)."""
    import zlib

    squeeze = zlib.compressobj(9)
    chunk = b" " * (1024 * 1024)
    comp = b"".join(squeeze.compress(chunk) for _ in range(megabytes)) + squeeze.flush()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R >>",
            b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(comp) + comp + b"\nendstream"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def test_a_pdf_with_too_many_pages_is_refused_before_it_is_parsed(vendor, monkeypatch, tmp_path):
    from app import extract

    content = _pages(scan.MAX_PAGES + 1)
    assert check(vendor, "tax_certificate", content).json() == doccheck.answer("could_not_read", ["too_many_pages"])
    at_limit = check(vendor, "tax_certificate", _pages(scan.MAX_PAGES)).json()  # blank, but not too long
    assert "too_many_pages" not in [r["code"] for r in at_limit["reasons"]]
    # The final run's reader refuses it the same way, before any parser: a person looks at it.
    monkeypatch.setattr(extract, "pdf_text", lambda *_: (_ for _ in ()).throw(AssertionError("parsed")))
    path = tmp_path / "long.pdf"
    path.write_bytes(content)
    result = extract.extract(path, "tax_certificate")
    assert result["readable"] is False and "pages" in result["notes"]


def test_a_check_that_runs_too_long_is_killed(vendor, monkeypatch):
    import multiprocessing

    monkeypatch.setattr(doccheck, "CHECK_SECONDS", 0.01)  # less than the child needs to start
    body = check(vendor, "tax_certificate", sample("01_happy_india", "gst_certificate.pdf")).json()
    assert body == doccheck.answer("could_not_read", ["cant_read_text"])
    assert not [p for p in multiprocessing.active_children() if p.is_alive()]
    assert portal._check_slots.acquire(blocking=False) and portal._check_slots.acquire(blocking=False)  # both free
    portal._check_slots.release()
    portal._check_slots.release()


def test_a_decompression_bomb_hits_the_memory_limit_not_the_server(tmp_path):
    """A 300 MB content stream in a small file: the child dies at its memory limit, a normal scan under the same
    limit is fine, and the answer is a plain "couldn't read"."""
    import asyncio

    limit = 400 * 1024 * 1024
    bomb = tmp_path / "bomb.pdf"
    bomb.write_bytes(_bomb(300))
    assert bomb.stat().st_size < 2 * 1024 * 1024
    result = asyncio.run(doccheck.run_isolated(bomb, "tax_certificate", memory=limit))
    assert result == doccheck.answer("could_not_read", ["cant_read_text"])
    good = asyncio.run(doccheck.run_isolated(SAMPLES / "01_happy_india" / "gst_certificate.pdf", "tax_certificate",
                                             memory=limit))
    assert good == OK


def test_a_vendor_who_goes_away_stops_the_child_at_once():
    import asyncio
    import time

    async def gone():
        return True

    started = time.monotonic()
    result = asyncio.run(doccheck.run_isolated(SAMPLES / "02_happy_india_scanned" / "bank_letter_scan.pdf",
                                               "bank_letter", gone=gone))
    assert result == doccheck.answer("could_not_read", ["cant_read_text"])
    assert time.monotonic() - started < 5


def test_the_child_answer_is_rebuilt_from_the_fixed_lists():
    assert doccheck._rebuilt({"status": "ok", "codes": []}) == OK
    for forged in ({"status": "approved", "codes": []}, {"status": "ok", "codes": ["fraud"]}, "ok", None,
                   {"status": "ok", "codes": "x"}):
        assert doccheck._rebuilt(forged) == doccheck.answer("could_not_read", ["cant_read_text"])


# ------------------------------------------------------------------ no editing check, same work for any scan (I2)

def _counting(monkeypatch) -> dict:
    """Count every call to the scan functions a check could make; error-level analysis must never be one."""
    counts: dict = {}
    for name in ("embedded_jpeg", "page_image", "image_features", "ocr", "quality", "first_page_too_large",
                 "too_many_pages", "render_page", "prepare_for_ocr"):
        real = getattr(scan, name)

        def counted(*a, _real=real, _name=name, **k):
            counts[_name] = counts.get(_name, 0) + 1
            return _real(*a, **k)

        monkeypatch.setattr(scan, name, counted)
    for name in ("ela_score", "ela_map", "edited", "analyse", "forgery_threshold"):
        monkeypatch.setattr(scan, name, lambda *a, _n=name, **k: (_ for _ in ()).throw(AssertionError(_n)))
    return counts


@needs_ocr
def test_the_live_check_never_runs_the_editing_check_and_does_the_same_work_for_an_edited_scan(monkeypatch):
    counts = _counting(monkeypatch)
    assert doccheck.check(SAMPLES / "08_edge_edited_scan" / "bank_letter_scan.pdf", "bank_letter") == OK
    edited = dict(counts)
    counts.clear()
    assert doccheck.check(SAMPLES / "02_happy_india_scanned" / "bank_letter_scan.pdf", "bank_letter") == OK
    assert edited == counts and edited.get("quality") == 1, (edited, counts)


# ------------------------------------------------------------------ a correction can withdraw a request (M1)

def _blurry_with_request(vendor) -> str:
    response = _send(vendor, "09_edge_blurry_photo", {"document_reviews": {
        "tax_certificate": {"review_requested": True, "note": "please look"}}})
    _settle()
    run_id = response.json()["run_id"]
    assert _result(run_id)["pending_kind"] == "vendor_action"
    return run_id


def _correct(vendor, run_id: str, patch: dict):
    fix, docs = samples.load_patch("09_edge_blurry_photo")
    fix.update(patch)
    response = vendor.post(f"/api/portal/runs/{run_id}/resubmit", data={"submission": json.dumps(fix)},
                           files={k: (f, c, "application/pdf") for k, (f, c) in docs.items()})
    assert response.status_code == 201, response.text
    _settle()
    return _result(response.json()["run_id"])


def test_the_vendor_sees_their_own_requests_on_the_correction_form(vendor):
    run_id = _blurry_with_request(vendor)
    detail = vendor.get(f"/api/portal/runs/{run_id}").json()
    assert detail["review_requested_documents"] == ["tax_certificate"]
    assert "please look" not in json.dumps(detail)


def test_a_kept_file_keeps_its_request_unless_the_correction_withdraws_it(vendor):
    kept = _correct(vendor, _blurry_with_request(vendor), {})
    assert "vendor_asked_review:tax_certificate" in {c["id"] for c in kept["checks"]}
    assert kept["pending_kind"] == "internal_review"
    withdrawn = _correct(vendor, _blurry_with_request(vendor),
                         {"document_reviews": {"tax_certificate": {"review_requested": False}}})
    assert not any(c["id"].startswith("vendor_asked_review") for c in withdrawn["checks"])
    assert withdrawn["status"] == "approved"
