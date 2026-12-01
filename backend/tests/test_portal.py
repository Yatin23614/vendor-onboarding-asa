"""The vendor portal API: a vendor submits and follows only their own submissions, in safe words."""

import json
import re

import pytest

from app import auth, db, samples
from tests.test_permissions import _settle

NAMES = [s["name"] for s in samples.list_samples()]
SAFE_KEYS = {"id", "vendor_name", "created_at", "status_word", "messages"}
LIST_KEYS = {"id", "vendor_name", "created_at", "status_word", "needs_you"}
BANNED = re.compile(r"sanction|fraud|forg|registry|watchlist|risk", re.I)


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
    assert vendor.get(f"/api/portal/runs/{asked}").status_code == 404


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
    text = json.dumps([vendor.get("/api/portal/runs").json(), vendor.get(f"/api/portal/runs/{run_id}").json()])
    assert not BANNED.search(text), (name, BANNED.search(text).group(0))
