"""The vendor portal API: a vendor submits and follows only their own submissions, in safe words."""

import json
import re
from pathlib import Path

import pytest

from app import auth, db, samples
from tests.test_permissions import _settle

NAMES = [s["name"] for s in samples.list_samples()]
SAFE_KEYS = {"id", "vendor_name", "created_at", "status_word", "status_line", "asks", "asked_fields", "asked_documents",
             "country", "messages", "review_requested_documents", "tracking"}  # asked_*: form field paths and document types only (walkthrough 13)
LIST_KEYS = {"id", "vendor_name", "created_at", "status_word", "needs_you"}
BANNED = re.compile(r"sanction|fraud|forg|registry|watchlist|risk|borrow|belongs to", re.I)


def submit(client, name: str, path: str = "/api/portal/runs"):
    data, files = samples.load(name)
    opened = {k: (f, c, "application/pdf") for k, (f, c) in files.items()}
    return client.post(path, data={"submission": json.dumps(data)},
                       files={k: (v[0], v[1], v[2]) for k, v in opened.items()})


def submit_and_wait(client, name: str) -> str:
    response = submit(client, name)
    assert response.status_code == 201, response.text
    _settle()
    return response.json()["run_id"]


def second_vendor():
    from fastapi.testclient import TestClient

    from app.main import app

    auth.create_user("other-vendor@example.test", "Other Vendor", "vendor", "another-long-password",
                     actor="test", company_name="Other Vendor Ltd")
    client = TestClient(app)
    response = client.post("/api/auth/login", json={"email": "other-vendor@example.test",
                                                    "password": "another-long-password"})
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = response.json()["csrf"]
    return client


def test_vendor_submits_and_sees_only_safe_fields(as_role):
    vendor = as_role("vendor")
    run_id = submit_and_wait(vendor, "01_happy_india")
    listed = vendor.get("/api/portal/runs").json()
    assert [set(r) for r in listed] == [LIST_KEYS]
    detail = vendor.get(f"/api/portal/runs/{run_id}").json()
    assert set(detail) == SAFE_KEYS
    assert detail["id"] == run_id and detail["status_word"] == "Approved"
    assert all(set(m) == {"at", "subject", "body"} for m in detail["messages"]) and detail["messages"]
    owner = db.conn().execute("SELECT owner_user_id FROM runs WHERE id = ?", (run_id,)).fetchone()[0]
    assert owner == auth.find_user("vendor@example.test")["id"]
    audit = db.conn().execute("SELECT actor FROM audit WHERE run_id = ? AND action = 'submission_received'",
                              (run_id,)).fetchone()[0]
    assert audit == "vendor@example.test"


def test_vendor_cannot_see_other_runs(as_role):
    vendor = as_role("vendor")
    staff = as_role("reviewer")
    mine = submit_and_wait(vendor, "01_happy_india")
    data, files = samples.load("01_happy_india")
    staff_run = staff.post("/api/runs", data={"submission": json.dumps(data)}).json()["run_id"]
    _settle()
    other = second_vendor()
    for run_id in (mine, staff_run, "R-NOPE"):
        client = other if run_id == mine else vendor
        for response in (client.get(f"/api/portal/runs/{run_id}"),
                         client.post(f"/api/portal/runs/{run_id}/resubmit", data={"submission": "{}"})):
            assert response.status_code == 404, (run_id, response.text)
            assert response.json() == {"detail": "Not found"}
    assert other.get("/api/portal/runs").json() == []
    assert [r["id"] for r in vendor.get("/api/portal/runs").json()] == [mine]
    assert db.conn().execute("SELECT owner_user_id FROM runs WHERE id = ?", (staff_run,)).fetchone()[0] is None


@pytest.mark.parametrize("name,word", [("01_happy_india", "Approved"),
                                       ("09_edge_blurry_photo", "We need something from you"),
                                       ("03_edge_personal_bank_account", "We need something from you"),
                                       ("08_edge_edited_scan", "Being checked")])
def test_status_words(as_role, name, word):
    vendor = as_role("vendor")
    run_id = submit_and_wait(vendor, name)
    assert vendor.get(f"/api/portal/runs/{run_id}").json()["status_word"] == word
    row = vendor.get("/api/portal/runs").json()[0]
    assert row["needs_you"] is (word == "We need something from you")


def test_status_word_mapping():
    from app import portal

    def word(status, kind=None, done=0):
        return portal.status_word({"id": "x", "status": status, "pending_kind": kind, "stages_done": done})

    assert word("running", done=0) == "Received"
    assert word("running", done=1) == "Being checked"
    assert word("pending", "internal_review") == "Being checked"
    assert word("pending", "vendor_action") == "We need something from you"
    assert word("approved") == "Approved"
    assert word("rejected") == "Not approved"
    assert word("error") == "Being checked"


def test_resubmit_only_when_asked(as_role):
    vendor = as_role("vendor")
    approved = submit_and_wait(vendor, "01_happy_india")
    response = vendor.post(f"/api/portal/runs/{approved}/resubmit", data={"submission": "{}"})
    assert response.status_code == 409
    assert response.json() == {"detail": "There is nothing to correct right now."}

    asked = submit_and_wait(vendor, "09_edge_blurry_photo")
    patch, files = samples.load_patch("09_edge_blurry_photo")
    again = vendor.post(f"/api/portal/runs/{asked}/resubmit", data={"submission": json.dumps(patch)},
                        files={k: (v[0], v[1], "application/pdf") for k, v in files.items()})
    assert again.status_code == 201, again.text
    _settle()
    new_id = again.json()["run_id"]
    assert new_id != asked
    owner = db.conn().execute("SELECT owner_user_id FROM runs WHERE id IN (?, ?)", (asked, new_id)).fetchall()
    assert len({r[0] for r in owner}) == 1 and owner[0][0] is not None
    # the old run is superseded: it is a known run of theirs, so a second correction is a 409
    second = vendor.post(f"/api/portal/runs/{asked}/resubmit", data={"submission": "{}"})
    assert second.status_code == 409
    assert second.json() == {"detail": "There is nothing to correct right now."}
    # and the list shows only the newest run of the chain
    ids = [r["id"] for r in vendor.get("/api/portal/runs").json()]
    assert new_id in ids and asked not in ids
    assert vendor.get(f"/api/portal/runs/{asked}").json() == {"moved_to": new_id}  # the owner is sent on


def test_empty_legal_name_falls_back_to_account_company(as_role):
    vendor = as_role("vendor")
    data, _ = samples.load("01_happy_india")
    data["company"]["legal_name"] = ""
    response = vendor.post("/api/portal/runs", data={"submission": json.dumps(data)})
    assert response.status_code == 201, response.text
    _settle()
    assert vendor.get("/api/portal/runs").json()[0]["vendor_name"] == auth.DEMO_VENDOR_COMPANY


@pytest.mark.parametrize("name", NAMES)
def test_messages_never_name_internal_reasons(as_role, name):
    vendor = as_role("vendor")
    run_id = submit_and_wait(vendor, name)
    own = samples.load(name)[0]["company"]["legal_name"]
    text = json.dumps([vendor.get("/api/portal/runs").json(), vendor.get(f"/api/portal/runs/{run_id}").json()])
    outbox = json.dumps([dict(r) for r in db.conn().execute("SELECT subject, body FROM outbox").fetchall()])
    for blob in (text, outbox):
        assert not BANNED.search(blob), (name, BANNED.search(blob).group(0))
        own_id = db.conn().execute("SELECT id FROM vendors WHERE run_id = ?", (run_id,)).fetchone()
        theirs = [v for v in re.findall(r"V-\d+", blob) if not own_id or v != own_id[0]]
        assert not theirs, (name, theirs)  # only the vendor's own new ID may appear
        for other in db.conn().execute("SELECT legal_name FROM vendors").fetchall():
            if other[0] != own and not own.startswith(other[0]) and not other[0].startswith(own):
                assert other[0] not in blob, (name, other[0])


def test_duplicate_vendor_email_is_generic_but_staff_keep_the_reason(as_role):
    vendor, staff = as_role("vendor"), as_role("reviewer")
    submit_and_wait(vendor, "01_happy_india")  # onboards Brightline
    again = submit_and_wait(vendor, "01_happy_india")  # the same tax ID again
    body = vendor.get(f"/api/portal/runs/{again}").json()["messages"][0]["body"]
    assert "We couldn't accept the registration for" in body and "if you have questions" in body
    assert "match" not in body and "on file" not in body and "already" not in body
    assert "V-" not in body and "onboarded" not in body
    detail = staff.get(f"/api/runs/{again}").json()
    reason = next(c["reason"] for c in detail["result"]["checks"] if c["id"] == "duplicate_vendor")
    assert "already belongs to vendor V-" in reason


def test_oversized_upload_is_refused_before_a_run_is_made(as_role, monkeypatch):
    vendor = as_role("vendor")
    big = {"tax_certificate": ("a.pdf", b"%PDF" + b"0" * (11 * 1024 * 1024), "application/pdf")}
    response = vendor.post("/api/portal/runs", data={"submission": "{}"}, files=big)
    assert response.status_code == 413 and response.json() == {"detail": "This upload is too large."}
    from app import upload_guard

    monkeypatch.setattr(upload_guard, "MAX_FORM_BYTES", 1024 * 1024)  # the guard, not the per-file cap, answers
    small = {"tax_certificate": ("a.pdf", b"%PDF" + b"0" * (2 * 1024 * 1024), "application/pdf")}
    assert vendor.post("/api/portal/runs", data={"submission": "{}"}, files=small).status_code == 413
    assert db.conn().execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


def test_a_lying_or_missing_content_length_is_refused(as_role):
    vendor = as_role("vendor")
    headers = {"content-type": "multipart/form-data; boundary=x", "content-length": str(10 ** 9)}
    assert vendor.post("/api/portal/runs", content=b"", headers=headers).status_code == 413
    assert vendor.post("/api/portal/runs", content=iter([b"--x--"]),
                       headers={"content-type": "multipart/form-data; boundary=x"}).status_code == 413
    assert db.conn().execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


def test_a_long_submission_field_is_refused(as_role):
    vendor = as_role("vendor")
    response = vendor.post("/api/portal/runs", data={"submission": json.dumps({"x": "y" * 70000})})
    assert response.status_code == 413


def test_too_many_in_progress_gets_429(as_role):
    vendor = as_role("vendor")
    uid = auth.find_user("vendor@example.test")["id"]
    for i in range(3):
        db.conn().execute("INSERT INTO runs (id, created_at, status, submission, owner_user_id) "
                          "VALUES (?, ?, 'running', '{}', ?)", (f"R-BUSY{i}", db.now(), uid))
    response = vendor.post("/api/portal/runs", data={"submission": "{}"})
    assert response.status_code == 429
    assert response.json() == {"detail": "You have sent a lot today. Try again tomorrow, or wait for your "
                                         "earlier submissions to finish."}
    assert vendor.post("/api/portal/runs/R-BUSY0/resubmit", data={"submission": "{}"}).status_code == 409


def test_ten_a_day_gets_429_and_a_new_day_resets(as_role, monkeypatch):
    import datetime

    vendor = as_role("vendor")
    uid = auth.find_user("vendor@example.test")["id"]
    for i in range(10):
        db.conn().execute("INSERT INTO runs (id, created_at, status, submission, owner_user_id) "
                          "VALUES (?, ?, 'approved', '{}', ?)", (f"R-DONE{i}", db.now(), uid))
    assert vendor.post("/api/portal/runs", data={"submission": "{}"}).status_code == 429
    tomorrow = auth._now() + datetime.timedelta(days=1)
    monkeypatch.setattr(auth, "_now", lambda: tomorrow)
    response = vendor.post("/api/portal/runs", data={"submission": "{}"})
    assert response.status_code != 429, response.text
    _settle()


def test_second_correction_of_the_same_run_is_refused_in_the_database(as_role):
    from app import pipeline
    from app.main import _get_run

    vendor = as_role("vendor")
    asked = submit_and_wait(vendor, "09_edge_blurry_photo")
    parent = _get_run(asked)  # both corrections read the run before either was sent
    patch, files = samples.load_patch("09_edge_blurry_photo")
    sub = pipeline.submission(pipeline.merge(parent["submission"], patch))
    first = pipeline.create_run(sub, files, source="resubmission", parent=parent, background=False)
    with pytest.raises(pipeline.AlreadyCorrected):
        pipeline.create_run(sub, files, source="resubmission", parent=parent, background=False)
    assert db.conn().execute("SELECT superseded_by FROM runs WHERE id = ?", (asked,)).fetchone()[0] == first
    assert db.conn().execute("SELECT COUNT(*) FROM runs WHERE parent_id = ?", (asked,)).fetchone()[0] == 1


# ---------------------------------------------------------------- final review fixes

def test_a_bad_submission_is_not_echoed_back(as_role):
    vendor = as_role("vendor")
    bad = {"bank": {"account_number": {"secret": "123456789012"}}, "annual_spend_usd": "SECRET-TEXT"}
    response = vendor.post("/api/portal/runs", data={"submission": json.dumps(bad)})
    assert response.status_code == 422, response.text
    assert "123456789012" not in response.text and "SECRET-TEXT" not in response.text
    detail = response.json()["detail"]
    assert detail and all(set(e) <= {"loc", "msg", "type"} for e in detail), detail
    assert {tuple(e["loc"]) for e in detail} >= {("bank", "account_number"), ("annual_spend_usd",)}
    assert db.conn().execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


def _stored_upload_keys() -> set[str]:
    from app import files

    root = files.store().root / "uploads"
    return {f"uploads/{p.name}" for p in root.glob("*.pdf")} if root.exists() else set()


def test_a_lost_correction_race_leaves_no_files_or_document_rows(as_role):
    from app import files, pipeline
    from app.main import _get_run

    vendor = as_role("vendor")
    asked = submit_and_wait(vendor, "09_edge_blurry_photo")
    parent = _get_run(asked)
    patch, sample_files = samples.load_patch("09_edge_blurry_photo")
    sub = pipeline.submission(pipeline.merge(parent["submission"], patch))
    first = pipeline.create_run(sub, sample_files, source="resubmission", parent=parent, background=False)
    keys_before = _stored_upload_keys()
    docs_before = db.conn().execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    # the loser sends one document the winner also sent (shared bytes) and one nobody else has
    shared_type, shared = next(iter(sample_files.items()))
    late = {shared_type: shared, "bank_letter": ("late.pdf", b"%PDF-1.4 only the loser sent this")}
    with pytest.raises(pipeline.AlreadyCorrected):
        pipeline.create_run(sub, late, source="resubmission", parent=parent, background=False)
    assert _stored_upload_keys() == keys_before  # the new file is gone, the shared one stays
    assert files.get(f"uploads/{files.sha256(shared[1])}.pdf") is not None
    assert db.conn().execute("SELECT COUNT(*) FROM documents").fetchone()[0] == docs_before
    assert db.conn().execute("SELECT superseded_by FROM runs WHERE id = ?", (asked,)).fetchone()[0] == first


def test_a_failure_inside_create_run_leaves_no_files_or_rows(monkeypatch):
    from app import pipeline

    def broken_audit(*args, **kwargs):
        raise RuntimeError("the database went away")

    monkeypatch.setattr(db, "audit", broken_audit)
    sub = pipeline.submission({})
    with pytest.raises(RuntimeError):
        pipeline.create_run(sub, {"tax_certificate": ("t.pdf", b"%PDF-1.4 a fresh file")}, source="form",
                            background=False)
    assert _stored_upload_keys() == set()
    assert db.conn().execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0
    assert db.conn().execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


def test_an_errored_run_tells_the_vendor_we_are_looking_into_it(as_role):
    from app import portal

    vendor = as_role("vendor")
    uid = auth.find_user("vendor@example.test")["id"]
    db.conn().execute("INSERT INTO runs (id, created_at, status, vendor_name, submission, owner_user_id) "
                      "VALUES ('R-BROKE', ?, 'error', 'Mine Ltd', '{}', ?)", (db.now(), uid))
    detail = vendor.get("/api/portal/runs/R-BROKE").json()
    assert detail["status_word"] == "Being checked"
    assert detail["status_line"] == portal.PROBLEM_LINE == "We're looking into a problem with your submission."
    ok = submit_and_wait(vendor, "01_happy_india")
    assert vendor.get(f"/api/portal/runs/{ok}").json()["status_line"] is None


def test_a_superseded_run_points_its_owner_to_the_newest(as_role):
    vendor = as_role("vendor")
    asked = submit_and_wait(vendor, "09_edge_blurry_photo")
    patch, files = samples.load_patch("09_edge_blurry_photo")
    again = vendor.post(f"/api/portal/runs/{asked}/resubmit", data={"submission": json.dumps(patch)},
                        files={k: (v[0], v[1], "application/pdf") for k, v in files.items()})
    assert again.status_code == 201, again.text
    _settle()
    newest = again.json()["run_id"]
    response = vendor.get(f"/api/portal/runs/{asked}")
    assert response.status_code == 200 and response.json() == {"moved_to": newest}
    other = second_vendor()
    assert other.get(f"/api/portal/runs/{asked}").status_code == 404
    assert other.get(f"/api/portal/runs/{newest}").status_code == 404


def test_the_procurement_contact_is_shown_to_vendors(as_role, monkeypatch):
    vendor = as_role("vendor")
    assert vendor.get("/api/portal/contact").json() == {"email": "procurement@example.test"}
    monkeypatch.setenv("VO_PROCUREMENT_CONTACT", "buying@example.test")
    assert vendor.get("/api/portal/contact").json() == {"email": "buying@example.test"}


def test_cleanup_keeps_a_key_another_request_is_storing(monkeypatch):
    from app import files, pipeline

    content = b"%PDF-1.4 two requests send the same bytes"
    key = f"uploads/{files.sha256(content)}.pdf"
    other_request_keys: list[str] = []
    pipeline._put_upload(content, other_request_keys)  # a second request has stored it and is still going

    def broken_audit(*args, **kwargs):
        raise RuntimeError("the database went away")

    monkeypatch.setattr(db, "audit", broken_audit)
    with pytest.raises(RuntimeError):
        pipeline.create_run(pipeline.submission({}), {"tax_certificate": ("t.pdf", content)}, source="form",
                            background=False)
    assert files.exists(key)  # the failing run must not delete what the other request depends on
    pipeline._release_uploads([key])
    pipeline._remove_unreferenced(other_request_keys)  # once the other request lets go, it can be cleaned up
    assert not files.exists(key)
    assert not pipeline._in_flight


def test_the_file_store_is_not_called_while_the_in_flight_lock_is_held(monkeypatch):
    from app import files, pipeline

    seen = []
    real_put, real_exists, real_delete = files.put, files.exists, files.delete

    def watching(real, name):
        def call(*args, **kwargs):
            seen.append((name, pipeline._in_flight_lock.locked()))
            return real(*args, **kwargs)
        return call

    monkeypatch.setattr(files, "put", watching(real_put, "put"))
    monkeypatch.setattr(files, "exists", watching(real_exists, "exists"))

    def broken_audit(*args, **kwargs):
        raise RuntimeError("the database went away")

    monkeypatch.setattr(db, "audit", broken_audit)
    with pytest.raises(RuntimeError):
        pipeline.create_run(pipeline.submission({}), {"tax_certificate": ("t.pdf", b"%PDF-1.4 lock check")},
                            source="form", background=False)
    assert {"put", "exists"} <= {name for name, _ in seen}
    assert not any(locked for name, locked in seen if name in ("put", "exists"))


def test_two_identical_requests_that_both_fail_leave_no_orphan(monkeypatch):
    import threading

    from app import files, pipeline

    content = b"%PDF-1.4 both requests send this and both fail"
    key = f"uploads/{files.sha256(content)}.pdf"
    real = pipeline._put_upload
    stored, go = {}, {}
    for name in "AB":
        stored[name], go[name] = threading.Event(), threading.Event()

    def put_then_fail(data, new_keys, held=None):
        name = threading.current_thread().name
        result = real(data, new_keys, held)
        stored[name].set()
        assert go[name].wait(10)
        raise RuntimeError(f"request {name} failed")

    monkeypatch.setattr(pipeline, "_put_upload", put_then_fail)
    errors = {}

    def request(name):
        try:
            pipeline.create_run(pipeline.submission({}), {"tax_certificate": ("t.pdf", content)}, source="form",
                                background=False)
        except RuntimeError as e:
            errors[name] = e

    a = threading.Thread(target=request, args=("A",), name="A")
    a.start()
    assert stored["A"].wait(10)  # A stored the file first, so only A sees it as new
    b = threading.Thread(target=request, args=("B",), name="B")
    b.start()
    assert stored["B"].wait(10)
    go["A"].set()
    a.join(10)
    assert files.exists(key)  # B still holds it
    go["B"].set()
    b.join(10)
    assert set(errors) == {"A", "B"}
    assert not files.exists(key)  # B is the last to let go, and it cleans up although it did not store first
    assert not pipeline._in_flight


def test_cleanup_does_not_delete_a_file_a_run_committed_between_its_checks(monkeypatch):
    from app import files, pipeline

    content = b"%PDF-1.4 a holder commits while another request cleans up"
    key = f"uploads/{files.sha256(content)}.pdf"
    failing_keys: list[str] = []
    pipeline._put_upload(content, failing_keys)  # request C stored it first ...
    pipeline._release_uploads([key])  # ... and has let go, so the count is 0

    real = pipeline._referenced
    calls = []

    def holder_commits_after_the_first_check(k):
        answer = real(k)
        calls.append(answer)
        if len(calls) == 1:  # request H holds the same key, commits its document row, releases (count 0 again)
            held: list[str] = []
            pipeline._put_upload(content, [], held)
            db.conn().execute("INSERT INTO documents (id, run_id, declared_type, filename, sha256, path) "
                              "VALUES ('h1', 'R-H', 'tax_certificate', 't.pdf', ?, ?)", (files.sha256(content), key))
            pipeline._release_uploads(held)
        return answer

    monkeypatch.setattr(pipeline, "_referenced", holder_commits_after_the_first_check)
    pipeline._remove_unreferenced(failing_keys)
    assert calls[0] is False  # the early check saw nothing
    assert files.exists(key)  # but the committed run still has its file


def test_a_vendor_can_fix_a_bad_phone_number_from_the_portal(as_role):
    """H1 review I2: a phone in a bad layout waits on the vendor; the correction form now has the phone field,
    and a corrected phone passes the check (and the run is approved)."""
    vendor = as_role("vendor")
    data, files = samples.load("01_happy_india")
    data["contact"]["phone"] = "98765 4321 ext 2"
    opened = {k: (f, c, "application/pdf") for k, (f, c) in files.items()}
    response = vendor.post("/api/portal/runs", data={"submission": json.dumps(data)}, files=opened)
    assert response.status_code == 201, response.text
    _settle()
    first = response.json()["run_id"]
    row = db.conn().execute("SELECT pending_kind, result FROM runs WHERE id = ?", (first,)).fetchone()
    assert row["pending_kind"] == "vendor_action"
    assert {c["id"]: c for c in json.loads(row["result"])["checks"]}["phone"]["result"] == "failed"

    again = vendor.post(f"/api/portal/runs/{first}/resubmit",
                        data={"submission": json.dumps({"contact": {"phone": "+91 98765 43210"}})})
    assert again.status_code == 201, again.text
    _settle()
    row = db.conn().execute("SELECT status, result FROM runs WHERE id = ?", (again.json()["run_id"],)).fetchone()
    assert not [c for c in json.loads(row["result"])["checks"] if c["id"] == "phone" and c["result"] == "failed"]
    assert row["status"] == "approved"


def test_needs_you_lists_the_asks_even_when_no_email_could_be_sent(as_role):
    """Walkthrough 1: a bad contact email means no message, but the page still says what to fix."""
    vendor = as_role("vendor")
    data, files = samples.load("01_happy_india")
    data["contact"]["email"] = "not-an-email"
    response = vendor.post("/api/portal/runs", data={"submission": json.dumps(data)},
                           files={k: (f, c, "application/pdf") for k, (f, c) in files.items()})
    assert response.status_code == 201, response.text
    _settle()
    detail = vendor.get(f"/api/portal/runs/{response.json()['run_id']}").json()
    assert detail["status_word"] == "We need something from you"
    assert detail["messages"] == []
    assert "Please give a valid contact email." in detail["asks"]
    assert not BANNED.search(json.dumps(detail["asks"]))


def test_asks_are_empty_unless_we_need_something(as_role):
    vendor = as_role("vendor")
    run_id = submit_and_wait(vendor, "01_happy_india")
    assert vendor.get(f"/api/portal/runs/{run_id}").json()["asks"] == []


def test_an_ask_that_could_name_an_internal_check_becomes_generic():
    from app import portal

    result = {"checks": [
        {"id": "bank_holder:form", "group": "bank_holder", "result": "failed", "severity": "fixable",
         "request": "This looks like a fraud pattern; send another account."},
        {"id": "bank_holder:letter", "group": "bank_holder", "result": "failed", "severity": "fixable",
         "request": "A second row of the same group is not asked twice."},
        {"id": "email", "result": "failed", "severity": "fixable", "request": "Please give a valid contact email."},
        {"id": "sanctions:vendor", "result": "failed", "severity": "blocker", "request": None},
        {"id": "odd_one", "result": "failed", "severity": "fixable", "request": None},
        {"id": "phone", "result": "passed", "severity": "fixable", "request": "not asked"},
    ]}
    assert portal.asks(result) == ["Please check your bank details.", "Please give a valid contact email.",
                                   "Please check the details you sent."]
    assert portal.asks(None) == [] and portal.asks({}) == []


def test_the_email_asks_in_the_same_words_as_the_status_page():
    """Final review M8: the vendor_action email used the raw `request` text, the status page the filtered one.
    Now decide.decide makes `requests` with the same rule, and the email guards once more."""
    from app import decide, portal
    from app.pet.guard import BANNED as PIP_BANNED

    checks = [
        {"id": "bank_holder:form", "group": "bank_holder", "title": "t", "reason": "r", "result": "failed",
         "severity": "fixable", "request": "This looks like a fraud pattern; send another account."},
        {"id": "email", "group": "email", "title": "t", "reason": "r", "result": "failed", "severity": "fixable",
         "request": "Please give a valid contact email."},
    ]
    decision = decide.decide(checks)
    assert decision["requests"] == portal.asks({"checks": checks})
    sub = {"contact": {"email": "v@example.test"}, "company": {"legal_name": "Vera Ltd"}}
    body = decide.vendor_message(decision, sub, "R-1", None)["body"]
    assert "1. Please check your bank details." in body and "2. Please give a valid contact email." in body
    assert not PIP_BANNED.search(body)
    # A decision made elsewhere with a raw banned line still never puts it in the email.
    raw = {**decision, "requests": ["We found a sanctions match; send papers."]}
    body = decide.vendor_message(raw, sub, "R-1", None)["body"]
    assert not PIP_BANNED.search(body) and decide.GENERIC_ASK in body


# ------------------------------------------------------------------ walkthrough 13: the fields an ask is about

def test_the_status_page_names_the_fields_and_documents_asked_about(as_role):
    vendor = as_role("vendor")
    data, files = samples.load("01_happy_india")
    data["contact"]["email"] = "not-an-email"
    data["tax"]["pan"] = "BAD"
    response = vendor.post("/api/portal/runs", data={"submission": json.dumps(data)},
                           files={k: (f, c, "application/pdf") for k, (f, c) in files.items() if k != "bank_letter"})
    assert response.status_code == 201, response.text
    _settle()
    detail = vendor.get(f"/api/portal/runs/{response.json()['run_id']}").json()
    assert detail["status_word"] == "We need something from you"
    assert {"contact.email", "tax.pan"} <= set(detail["asked_fields"])
    assert detail["asked_documents"] == ["bank_letter"]
    assert detail["country"] == "IN"


def test_the_blurry_sample_points_at_its_document(as_role):
    vendor = as_role("vendor")
    run_id = submit_and_wait(vendor, "09_edge_blurry_photo")
    detail = vendor.get(f"/api/portal/runs/{run_id}").json()
    assert detail["asks"] and detail["asked_documents"]
    assert set(detail["asked_documents"]) <= {"tax_certificate", "incorporation_certificate", "bank_letter",
                                              "insurance_certificate"}


def test_nothing_is_pointed_at_unless_we_need_something(as_role):
    vendor = as_role("vendor")
    run_id = submit_and_wait(vendor, "01_happy_india")
    detail = vendor.get(f"/api/portal/runs/{run_id}").json()
    assert detail["asked_fields"] == [] and detail["asked_documents"] == [] and detail["country"] is None


def test_only_failed_fixable_rows_point_at_fields():
    """A review, blocker or warning row (a bank letter that differs, a sanctions hit) must never light up a field:
    that would tell the vendor what staff are looking at."""
    from app import portal

    result = {"checks": [
        {"id": "bank_letter_details", "result": "review", "severity": "review"},
        {"id": "holder:bank_letter", "result": "review", "severity": "review"},
        {"id": "shared_bank_account", "result": "failed", "severity": "blocker"},
        {"id": "bank_format:ifsc", "result": "passed", "severity": "info"},
        {"id": "insurance_expiry", "result": "warning", "severity": "warning"},
        {"id": "email", "result": "failed", "severity": "fixable"},
    ]}
    assert portal.asked_about(result) == {"fields": ["contact.email"], "documents": []}
    assert portal.asked_about(None) == {"fields": [], "documents": []}


def test_each_kind_of_ask_points_at_its_fields():
    from app import portal

    def about(ident, **evidence):
        return portal.asked_about({"checks": [{"id": ident, "result": "failed", "severity": "fixable",
                                               "evidence": evidence}]})

    assert about("required_fields", missing=["tax.tax_id", "category", "company.country"]) == \
        {"fields": ["tax.tax_id", "category"], "documents": []}  # country is not in the correction form
    assert about("doc_present:bank_letter") == {"fields": [], "documents": ["bank_letter"]}
    assert about("scan_quality:tax_certificate") == {"fields": [], "documents": ["tax_certificate"]}
    assert about("doc_type:not_a_document") == {"fields": [], "documents": []}
    assert about("bank_format:ifsc") == {"fields": ["bank.ifsc"], "documents": []}
    assert about("holder:bank_letter") == {"fields": ["bank.account_holder"], "documents": ["bank_letter"]}
    assert about("gst_state") == {"fields": ["tax.tax_id", "company.address.state"], "documents": []}
    assert about("lei_format") == {"fields": [], "documents": []}  # not a correction field
    assert about("something_new") == {"fields": [], "documents": []}


def test_every_fixable_check_is_mapped_to_what_it_asks_about():
    """A new fixable rule in checks.py needs a line in portal._ASKED (or a prefix rule), or the form would point
    at nothing for it."""
    from pathlib import Path

    from app import portal

    source = (Path(__file__).resolve().parents[1] / "app" / "checks.py").read_text()
    literal = set(re.findall(r'c\.fix\(\s*"([^"]+)"', source))
    prefixes = set(re.findall(r'c\.fix\(\s*f"([a-z_]+:)\{', source))
    passed_in = set(re.findall(r'"((?:name|holder):[a-z_]+)"', source))  # ids handed to _name_check, _check_bank_holder
    assert passed_in >= {"name:tax_certificate", "holder:form", "holder:bank_letter"}
    assert prefixes == {"doc_present:", "doc_type:", "scan_quality:", "bank_format:"}
    for ident in (literal | passed_in) - {"required_fields"}:
        assert ident in portal._ASKED, ident


PATCH_JS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "pages" / "portal" / "patch.js"


@pytest.mark.skipif(not PATCH_JS.exists(), reason="no frontend/src here (the Docker image has only the built files)")
def test_the_correction_fields_match_the_form():
    from app import portal

    patch_js = PATCH_JS.read_text()
    fields = re.findall(r"\['([a-z.]*)', '([a-z_0-9]+)', '", patch_js)
    assert tuple(f"{g}.{k}" if g else k for g, k in fields) == portal.CORRECTION_FIELDS
    for paths, _ in portal._ASKED.values():
        for path in paths:
            assert path in portal.CORRECTION_FIELDS or path in ("company.company_number", "company.lei"), path


def test_a_personal_bank_account_points_at_the_account_holder(as_role):
    vendor = as_role("vendor")
    run_id = submit_and_wait(vendor, "03_edge_personal_bank_account")
    detail = vendor.get(f"/api/portal/runs/{run_id}").json()
    assert detail["status_word"] == "We need something from you"
    assert "bank.account_holder" in detail["asked_fields"]
    assert detail["country"] == "IN"
