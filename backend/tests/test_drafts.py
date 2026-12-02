"""A vendor's draft: one per account, kept on the server, gone after a submit or 30 days."""

import datetime
import json

from app import db, samples
from tests.test_permissions import _settle
from tests.test_portal import second_vendor, submit

DATA = {"company": {"legal_name": "Half Done Ltd", "country": "IN"}, "tax": {"tax_id": "27AAPFU0939F1ZV"}}


def _put(client, data=DATA, base=None, **extra):
    return client.put("/api/portal/draft", json={"data": data, "base_updated_at": base, **extra})


def _has_draft(client) -> bool:
    """GET /draft is always 200 (walkthrough 11): "no draft" is null data, not a 404."""
    got = client.get("/api/portal/draft")
    assert got.status_code == 200, got.text
    body = got.json()
    assert (body["data"] is None) == (body["updated_at"] is None)
    return body["data"] is not None


def test_round_trip(as_role):
    vendor = as_role("vendor")
    empty = vendor.get("/api/portal/draft")
    assert empty.status_code == 200
    assert empty.json()["data"] is None and empty.json()["updated_at"] is None
    assert empty.json()["server_time"] == empty.headers["X-Server-Time"]
    saved = _put(vendor)
    assert saved.status_code == 200 and set(saved.json()) == {"updated_at"}
    got = vendor.get("/api/portal/draft")
    assert got.status_code == 200
    body = got.json()
    assert body["updated_at"] == saved.json()["updated_at"]
    assert body["data"]["company"]["legal_name"] == "Half Done Ltd"
    assert body["data"]["tax"]["tax_id"] == "27AAPFU0939F1ZV"
    # a second save replaces the first (one draft per account)
    again = _put(vendor, {"company": {"legal_name": "Second"}}, base=body["updated_at"])
    assert again.status_code == 200
    assert vendor.get("/api/portal/draft").json()["data"]["company"]["legal_name"] == "Second"
    assert db.conn().execute("SELECT COUNT(*) FROM drafts").fetchone()[0] == 1
    assert vendor.delete("/api/portal/draft").status_code == 204
    assert not _has_draft(vendor)
    assert vendor.delete("/api/portal/draft").status_code == 204  # nothing to delete is still fine


def test_a_draft_over_32kb_is_refused(as_role):
    vendor = as_role("vendor")
    big = {"company": {"legal_name": "x" * (33 * 1024)}}
    response = _put(vendor, big)
    assert response.status_code == 413
    assert response.json()["detail"] == "This draft is too large."
    assert not _has_draft(vendor)
    ok = {"company": {"legal_name": "x" * (20 * 1024)}}
    assert _put(vendor, ok).status_code == 200


def test_a_draft_is_checked_like_a_submission_and_never_echoes_input(as_role):
    vendor = as_role("vendor")
    response = _put(vendor, {"company": {"country": "ZZ-secret-value"}})
    assert response.status_code == 422
    assert "secret-value" not in response.text
    assert _put(vendor, "not an object").status_code == 422
    assert _put(vendor, {}).status_code == 200  # every field is optional


def test_files_are_never_kept_in_a_draft(as_role):
    vendor = as_role("vendor")
    _put(vendor, {**DATA, "documents": {"tax_certificate": "abc"}})
    assert "documents" not in json.loads(db.conn().execute("SELECT data FROM drafts").fetchone()[0])


def test_another_vendors_draft_is_never_visible(as_role):
    vendor = as_role("vendor")
    _put(vendor)
    other = second_vendor()
    assert not _has_draft(other)
    assert other.delete("/api/portal/draft").status_code == 204
    assert _has_draft(vendor)  # the other's delete touched nothing of ours


def test_a_draft_older_than_30_days_is_gone_and_deleted(as_role):
    vendor = as_role("vendor")
    _put(vendor)
    old = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=31)).isoformat(timespec="milliseconds")
    with db.transaction() as t:
        t.execute("UPDATE drafts SET updated_at = ?", (old,))
    assert not _has_draft(vendor)
    assert db.conn().execute("SELECT COUNT(*) FROM drafts").fetchone()[0] == 0
    # 29 days old is still there
    _put(vendor)
    recent = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=29)).isoformat(timespec="milliseconds")
    with db.transaction() as t:
        t.execute("UPDATE drafts SET updated_at = ?", (recent,))
    assert _has_draft(vendor)


def test_submitting_deletes_the_draft(as_role):
    vendor = as_role("vendor")
    _put(vendor)
    assert submit(vendor, "01_happy_india").status_code == 201
    _settle()
    assert not _has_draft(vendor)
    assert db.conn().execute("SELECT COUNT(*) FROM drafts").fetchone()[0] == 0


def test_a_failed_submit_keeps_the_draft(as_role):
    vendor = as_role("vendor")
    _put(vendor)
    bad = vendor.post("/api/portal/runs", data={"submission": json.dumps({"company": {"country": "ZZ"}})})
    assert bad.status_code == 422
    assert _has_draft(vendor)


def test_a_correction_keeps_a_draft_for_a_new_form(as_role):
    """Only a first submission clears the draft; a correction of an earlier run is not that form."""
    vendor = as_role("vendor")
    assert submit(vendor, "09_edge_blurry_photo").status_code == 201
    _settle()
    run_id = vendor.get("/api/portal/runs").json()[0]["id"]
    assert _put(vendor).status_code == 200
    patch, files = samples.load_patch("09_edge_blurry_photo")
    fixed = vendor.post(f"/api/portal/runs/{run_id}/resubmit", data={"submission": json.dumps(patch)},
                        files={k: (v[0], v[1], "application/pdf") for k, v in files.items()})
    assert fixed.status_code == 201, fixed.text
    _settle()
    assert _has_draft(vendor)


def test_a_staff_run_does_not_touch_any_draft(as_role):
    vendor = as_role("vendor")
    _put(vendor)
    data, files = samples.load("01_happy_india")
    staff = as_role("admin")
    response = staff.post("/api/runs", data={"submission": json.dumps(data)},
                          files={k: (v[0], v[1], "application/pdf") for k, v in files.items()})
    assert response.status_code == 200, response.text
    _settle()
    assert _has_draft(vendor)


def test_a_late_save_after_a_submit_does_not_bring_the_draft_back(as_role):
    """Tab A saved at T1, tab B sent the form (the draft is gone), then tab A's slow save arrives."""
    vendor = as_role("vendor")
    first = _put(vendor).json()["updated_at"]
    assert submit(vendor, "01_happy_india").status_code == 201
    _settle()
    late = _put(vendor, base=first)
    assert late.status_code == 409
    assert late.json()["detail"] == "This draft was already sent."
    assert not _has_draft(vendor)


def test_a_late_save_with_no_earlier_draft_is_refused_too(as_role):
    """Tab A opened with no draft and knows only the server's time then; tab B sends; tab A's first save arrives."""
    vendor = as_role("vendor")
    opened = vendor.get("/api/portal/draft")
    assert opened.status_code == 200 and opened.json()["data"] is None
    seen = opened.json()["server_time"]
    assert submit(vendor, "01_happy_india").status_code == 201
    _settle()
    assert _put(vendor, base=seen).status_code == 409
    assert not _has_draft(vendor)


def test_a_first_save_is_allowed_for_a_vendor_with_older_runs(as_role):
    vendor = as_role("vendor")
    assert submit(vendor, "01_happy_india").status_code == 201
    _settle()
    seen = vendor.get("/api/portal/draft").headers["X-Server-Time"]  # opened after the earlier run
    assert _put(vendor, base=seen).status_code == 200
    assert _has_draft(vendor)


def test_a_save_that_names_no_time_is_allowed_while_a_draft_exists(as_role):
    vendor = as_role("vendor")
    _put(vendor)
    assert _put(vendor, {"company": {"legal_name": "Again"}}, base=None).status_code == 200


def test_staff_cannot_use_drafts(as_role):
    for role in ("viewer", "reviewer", "admin"):
        client = as_role(role)
        assert client.get("/api/portal/draft").status_code == 403
        assert _put(client).status_code == 403
        assert client.delete("/api/portal/draft").status_code == 403


def test_signed_out_is_refused(api):
    assert api.get("/api/portal/draft").status_code == 401


def test_draft_saved_says_when(as_role):
    vendor = as_role("vendor")
    assert vendor.get("/api/portal/draft-saved").json() == {"updated_at": None}
    saved = vendor.put("/api/portal/draft", json={"data": {"company": {"legal_name": "Vera Ltd"}}}).json()
    assert vendor.get("/api/portal/draft-saved").json() == {"updated_at": saved["updated_at"]}
