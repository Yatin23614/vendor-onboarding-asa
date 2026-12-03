import re

import pytest

from app import db
from app.main import app

ROUTES = [("GET", "/api/runs", "viewer"), ("POST", "/api/runs/sample/01_happy_india", "reviewer"),
          ("POST", "/api/runs", "reviewer"), ("POST", "/api/runs/R-X/resubmit", "reviewer"),
          ("POST", "/api/runs/R-X/resubmit-sample", "reviewer"),
          ("POST", "/api/runs/R-X/review", "reviewer"), ("GET", "/api/audit/verify", "admin"),
          ("GET", "/api/models", "viewer"), ("GET", "/api/verifiers", "admin"), ("GET", "/api/documents/x", "viewer"),
          ("GET", "/api/bank-changes", "viewer"), ("GET", "/api/bank-changes/x", "viewer"),
          ("GET", "/api/bank-changes/x/letter", "reviewer"), ("POST", "/api/bank-changes/x/approve", "reviewer"),
          ("POST", "/api/bank-changes/x/confirm", "reviewer"), ("POST", "/api/bank-changes/x/reject", "reviewer"),
          ("GET", "/api/reminders/upcoming", "viewer"), ("POST", "/api/reminders/run", "admin"),
          ("POST", "/api/users/1/unlock", "admin"), ("GET", "/api/ela/x", "reviewer"),
          ("GET", "/api/ifsc/x", "reviewer")]
# The portal is for vendors only: staff roles are refused, and a vendor is allowed.
PORTAL_ROUTES = [("GET", "/api/portal/runs"), ("POST", "/api/portal/runs"), ("GET", "/api/portal/runs/R-X"),
                 ("POST", "/api/portal/runs/R-X/resubmit"), ("GET", "/api/portal/contact"),
                 ("GET", "/api/portal/draft"), ("GET", "/api/portal/draft-saved"), ("PUT", "/api/portal/draft"), ("DELETE", "/api/portal/draft"),
                 ("GET", "/api/portal/bank-record"), ("GET", "/api/portal/bank-changes"), ("POST", "/api/portal/bank-changes"),
                 ("GET", "/api/portal/bank-changes/x"), ("GET", "/api/portal/notices"),
                 ("POST", "/api/portal/documents/check"), ("GET", "/api/portal/ifsc/x")]
# Pip answers any signed-in account (vendor and staff alike): signed out is 401, a missing CSRF header is 403.
PET_ROUTES = [("POST", "/api/pet/hint"), ("POST", "/api/pet/ask")]
PET_BODIES = {"/api/pet/hint": {"step": "tax", "form": {}},
              "/api/pet/ask": {"question": "what is a gstin", "step": "tax"}}
# /api/users is checked in test_users_api.py
ROLES = ("viewer", "reviewer", "admin")
BODIES = {"/api/runs/R-X/review": {"action": "approve", "note": "fine by me"},
          "/api/bank-changes/x/approve": {"called_vendor": True, "note": "called them"},
          "/api/bank-changes/x/reject": {"note": "not confirmed"}}
OPEN = {("GET", "/api/health"), ("POST", "/api/auth/login"), ("GET", "/api/auth/demo"),
        ("POST", "/api/auth/signup"), ("POST", "/api/auth/forgot-password"), ("POST", "/api/auth/reset-password")}
ANY_SIGNED_IN_ROLE = ("/api/auth/", "/api/account/", "/api/pet/")


def _settle():
    """Wait for runs a test started in the background, so none is still writing when it ends."""
    import time

    for _ in range(400):
        if not db.conn().execute("SELECT COUNT(*) FROM runs WHERE status = 'running'").fetchone()[0]:
            return
        time.sleep(0.05)
    raise AssertionError("a background run did not finish")


def _api_operations():
    """Every method and path under /api, from the app's own route table (included routers too)."""
    found = []
    for path, methods in app.openapi()["paths"].items():
        if path.startswith("/api/"):
            concrete = re.sub(r"\{[^}]+\}", "x", path)
            found += [(method.upper(), concrete) for method in methods]
    return found


@pytest.mark.parametrize("method,path,minimum", ROUTES)
def test_each_route_needs_its_role(as_role, method, path, minimum):
    for role in ROLES:
        client = as_role(role)
        response = client.request(method, path, json=BODIES.get(path))
        if ROLES.index(role) < ROLES.index(minimum):
            assert response.status_code == 403, (role, response.text)
            assert response.json()["detail"] == "Your role can't do this"
        else:
            assert response.status_code not in (401, 403), (role, response.status_code, response.text)
    _settle()


@pytest.mark.parametrize("method,path", PORTAL_ROUTES)
def test_portal_routes_are_for_vendors_only(as_role, method, path):
    for role in ROLES:
        response = as_role(role).request(method, path)
        assert response.status_code == 403, (role, response.text)
        assert response.json()["detail"] == "Your role can't do this"
    response = as_role("vendor").request(method, path, data={"submission": "{}"})
    assert response.status_code not in (401, 403), (response.status_code, response.text)
    _settle()


@pytest.mark.parametrize("method,path", PET_ROUTES)
def test_pet_routes_answer_every_signed_in_role(as_role, method, path):
    for role in ("vendor", *ROLES):
        response = as_role(role).request(method, path, json=PET_BODIES[path])
        assert response.status_code == 200, (role, response.text)


def test_the_route_list_sees_included_routers():
    operations = set(_api_operations())
    for expected in [("GET", "/api/auth/me"), ("GET", "/api/auth/demo"), ("POST", "/api/users"),
                     ("PATCH", "/api/users/x"), ("POST", "/api/account/password"), ("GET", "/api/me/dashboard"),
                     ("GET", "/api/runs"), ("POST", "/api/runs"), ("POST", "/api/runs/x/resubmit"),
                     ("POST", "/api/runs/x/resubmit-sample"), ("POST", "/api/runs/sample/x"),
                     ("POST", "/api/pet/hint"), ("POST", "/api/pet/ask")]:
        assert expected in operations, expected
    assert len(operations) > 30


def test_signed_out_gets_401_on_every_api_route_but_the_open_ones(api):
    assert api.get("/api/health").status_code == 200
    assert api.get("/api/auth/demo").status_code == 200
    for method, path in _api_operations():
        if (method, path) in OPEN:
            continue
        response = api.request(method, path, json=BODIES.get(path))
        assert response.status_code == 401, (method, path, response.status_code)


def test_every_change_needs_at_least_a_reviewer(as_role):
    viewer = as_role("viewer")
    checked = 0
    for method, path in _api_operations():
        if method == "GET" or path.startswith(ANY_SIGNED_IN_ROLE):
            continue
        checked += 1
        response = viewer.request(method, path, json=BODIES.get(path))
        assert response.status_code == 403, (method, path, response.status_code)
        assert response.json()["detail"] == "Your role can't do this", (method, path)
    assert checked >= 11  # runs: sample, form, resubmit x2, review; users: add, change, password; bank changes


def test_no_api_docs_are_published(api):
    for path in ("/docs", "/redoc", "/openapi.json"):
        response = api.get(path)
        assert "swagger" not in response.text.lower() and '"openapi"' not in response.text, path


def test_review_is_recorded_under_the_signed_in_account(as_role, monkeypatch):
    import time

    monkeypatch.setenv("OCR_ENGINE", "off")  # the scan can't be read, so it waits for a person
    client = as_role("reviewer")
    run_id = client.post("/api/runs/sample/08_edge_edited_scan").json()["run_id"]
    for _ in range(200):
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] != "running":
            break
        time.sleep(0.05)
    assert run["pending_kind"] == "internal_review"
    response = client.post(f"/api/runs/{run_id}/review",
                           json={"action": "approve", "note": "Checked by hand.", "reviewer": "Someone Else"})
    assert response.status_code == 200
    assert response.json()["result"]["review"]["reviewer"] == "Demo reviewer"
    actors = {r[0] for r in db.conn().execute(
        "SELECT actor FROM audit WHERE run_id = ? AND action = 'review_approve'", (run_id,)).fetchall()}
    assert actors == {"reviewer@example.test"}
    submitted = db.conn().execute(
        "SELECT actor FROM audit WHERE run_id = ? AND action = 'submission_received'", (run_id,)).fetchone()[0]
    assert submitted == "reviewer@example.test"


def test_lowered_role_applies_on_next_request(as_role):
    client = as_role("reviewer")
    assert client.post("/api/runs/sample/01_happy_india").status_code == 200
    db.conn().execute("UPDATE users SET role = 'viewer' WHERE email = 'reviewer@example.test'")
    assert client.post("/api/runs/sample/01_happy_india").status_code == 403
    _settle()  # the first request started a run: it must not still be writing when the next test begins
