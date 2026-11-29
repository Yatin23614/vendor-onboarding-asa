import pytest

from app import db
from app.main import app

ROUTES = [("GET", "/api/runs", "viewer"), ("POST", "/api/runs/sample/01_happy_india", "reviewer"),
          ("POST", "/api/runs/R-X/review", "reviewer"), ("GET", "/api/audit/verify", "admin"),
          ("GET", "/api/models", "viewer"), ("GET", "/api/documents/x", "viewer")]
# /api/users is checked in Task 5, where it is built
ROLES = ("viewer", "reviewer", "admin")
BODIES = {"/api/runs/R-X/review": {"action": "approve", "note": "fine by me"}}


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


def test_every_api_route_is_covered():
    from fastapi.routing import APIRoute

    from app import auth

    def calls(dependant):
        found = {d.call for d in dependant.dependencies}
        for d in dependant.dependencies:
            found |= calls(d)
        return found

    open_routes = {"/api/health", "/api/auth/login"}
    checked = 0
    for route in app.routes:
        if not isinstance(route, APIRoute) or not route.path.startswith("/api/") or route.path in open_routes:
            continue
        checked += 1
        used = calls(route.dependant)
        assert auth.current_user in used or any(getattr(c, "__qualname__", "").startswith("require_role")
                                                for c in used), route.path
    assert checked > 15


def test_signed_out_gets_401_everywhere_but_health(api):
    assert api.get("/api/health").status_code == 200
    for method, path, _ in ROUTES:
        assert api.request(method, path, json=BODIES.get(path)).status_code == 401, path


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
