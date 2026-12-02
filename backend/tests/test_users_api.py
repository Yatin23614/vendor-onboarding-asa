import json

from fastapi.testclient import TestClient

from app import auth, db

PW = "a long enough pw"


def _login(api, email, password):
    client = TestClient(api.app)
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    if response.status_code == 200:
        client.headers["X-CSRF-Token"] = response.json()["csrf"]
    return client, response


def _own_password(email):
    """Skip the forced change of a temporary password, for tests about something else."""
    db.conn().execute("UPDATE users SET must_change_password = 0 WHERE email = ?", (email,))


def _add(admin, email="new@example.test", role="reviewer", password=PW, name="New Person"):
    return admin.post("/api/users", json={"email": email, "name": name, "role": role, "password": password})


def test_admin_adds_a_user_who_can_sign_in(api, as_role):
    admin = as_role("admin")
    created = _add(admin, email="  New@Example.test ")
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["email"] == "new@example.test" and body["role"] == "reviewer" and body["active"]
    assert "password_hash" not in body
    _, response = _login(api, "new@example.test", PW)
    assert response.status_code == 200
    listed = {u["email"]: u for u in admin.get("/api/users").json()}
    assert listed["new@example.test"]["last_sign_in"]
    assert set(listed["admin@example.test"]) == {"id", "email", "name", "role", "active", "created_at", "last_sign_in", "locked",
                                              "company_name"}


def test_user_creation_refusals(as_role):
    admin = as_role("admin")
    assert _add(admin).status_code == 201
    duplicate = _add(admin)
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"] == "An account with this email already exists"
    assert _add(admin, email="b@example.test", password="short").status_code == 422
    assert _add(admin, email="c@example.test", role="boss").status_code == 422


def test_non_admin_cannot_manage_users(as_role):
    admin = as_role("admin")
    target = _add(admin).json()["id"]
    reviewer = as_role("reviewer")
    assert reviewer.get("/api/users").status_code == 403
    assert _add(reviewer, email="x@example.test").status_code == 403
    assert reviewer.patch(f"/api/users/{target}", json={"role": "admin"}).status_code == 403
    assert reviewer.post(f"/api/users/{target}/password", json={"password": PW + "x"}).status_code == 403


def test_deactivating_signs_the_user_out(api, as_role):
    admin = as_role("admin")
    target = _add(admin).json()["id"]
    client, _ = _login(api, "new@example.test", PW)
    assert client.get("/api/auth/me").status_code == 200
    response = admin.patch(f"/api/users/{target}", json={"active": False})
    assert response.status_code == 200 and response.json()["active"] is False
    assert client.get("/api/auth/me").status_code == 401
    assert _login(api, "new@example.test", PW)[1].status_code == 401


def test_last_admin_cannot_be_removed(api, as_role):
    admin = as_role("admin")
    me = auth.find_user("admin@example.test")["id"]
    expected = "There must always be at least one active admin"
    for change in ({"role": "viewer"}, {"active": False}):
        response = admin.patch(f"/api/users/{me}", json=change)
        assert response.status_code == 409 and response.json()["detail"] == expected
    assert auth.get_user(me)["role"] == "admin" and auth.get_user(me)["active"]
    other = _add(admin, email="second@example.test", role="admin").json()["id"]
    assert admin.patch(f"/api/users/{me}", json={"role": "viewer"}).status_code == 200
    # the other one is now the only admin
    _own_password("second@example.test")
    second, _ = _login(api, "second@example.test", PW)
    assert second.patch(f"/api/users/{other}", json={"active": False}).status_code == 409


def test_an_inactive_admin_does_not_count(as_role):
    admin = as_role("admin")
    me = auth.find_user("admin@example.test")["id"]
    other = _add(admin, email="second@example.test", role="admin").json()["id"]
    assert admin.patch(f"/api/users/{other}", json={"active": False}).status_code == 200
    assert admin.patch(f"/api/users/{me}", json={"role": "reviewer"}).status_code == 409


def test_patch_unknown_user_and_role(as_role):
    admin = as_role("admin")
    assert admin.patch("/api/users/99999", json={"name": "x"}).status_code == 404
    me = auth.find_user("admin@example.test")["id"]
    assert admin.patch(f"/api/users/{me}", json={"role": "boss"}).status_code == 422
    renamed = admin.patch(f"/api/users/{me}", json={"name": " Alex "})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Alex"


def test_admin_set_password_ends_their_sessions(api, as_role):
    admin = as_role("admin")
    target = _add(admin).json()["id"]
    client, _ = _login(api, "new@example.test", PW)
    assert admin.post(f"/api/users/{target}/password", json={"password": "short"}).status_code == 422
    assert admin.post("/api/users/99999/password", json={"password": PW}).status_code == 404
    done = admin.post(f"/api/users/{target}/password", json={"password": "another long pw!"})
    assert done.status_code == 200
    assert client.get("/api/auth/me").status_code == 401
    assert _login(api, "new@example.test", PW)[1].status_code == 401
    assert _login(api, "new@example.test", "another long pw!")[1].status_code == 200


def test_admin_setting_their_own_password_keeps_their_session(as_role):
    admin = as_role("admin")
    me = auth.find_user("admin@example.test")["id"]
    assert admin.post(f"/api/users/{me}/password", json={"password": "my new long pw"}).status_code == 200
    assert admin.get("/api/auth/me").status_code == 200


def test_changing_your_password_ends_your_other_sessions(api, as_role):
    admin = as_role("admin")
    _add(admin)
    first, _ = _login(api, "new@example.test", PW)
    second, _ = _login(api, "new@example.test", PW)
    response = first.post("/api/account/password", json={"current": PW, "new": "brand new long pw"})
    assert response.status_code == 200
    assert first.get("/api/auth/me").status_code == 200
    assert second.get("/api/auth/me").status_code == 401
    assert _login(api, "new@example.test", "brand new long pw")[1].status_code == 200


def test_wrong_current_password_is_refused(api, as_role):
    admin = as_role("admin")
    _add(admin)
    client, _ = _login(api, "new@example.test", PW)
    response = client.post("/api/account/password", json={"current": "nope nope nope", "new": "brand new long pw"})
    assert response.status_code == 400 and response.json()["detail"] == "Your current password is wrong"
    weak = client.post("/api/account/password", json={"current": PW, "new": "short"})
    assert weak.status_code == 422
    assert _login(api, "new@example.test", PW)[1].status_code == 200


def test_sign_ins_list_shows_failures_too(api, as_role):
    admin = as_role("admin")
    _add(admin)
    _own_password("new@example.test")
    _login(api, "new@example.test", "wrong wrong wrong")
    client, _ = _login(api, "new@example.test", PW)
    rows = client.get("/api/account/sign-ins").json()
    assert [r["ok"] for r in rows[:2]] == [True, False]
    assert set(rows[0]) == {"at", "ok", "ip", "user_agent"}
    for _ in range(12):
        _login(api, "new@example.test", PW)
    assert len(client.get("/api/account/sign-ins").json()) == 10


def test_user_changes_are_in_the_audit_trail_without_passwords(api, as_role):
    admin = as_role("admin")
    secret = "super secret pw 123"
    target = _add(admin, password=secret).json()["id"]
    admin.patch(f"/api/users/{target}", json={"role": "viewer", "active": False})
    admin.post(f"/api/users/{target}/password", json={"password": secret + "2"})
    rows = db.conn().execute(
        "SELECT actor, action, detail FROM audit WHERE action IN ('user_created','user_updated','user_password_set') "
        "AND actor != 'test' ORDER BY id"
    ).fetchall()
    assert [r["action"] for r in rows] == ["user_created", "user_updated", "user_password_set"]
    for r in rows:
        assert r["actor"] == "admin@example.test"
        assert secret not in r["detail"] and "scrypt" not in r["detail"]
        assert "new@example.test" in r["detail"]
    updated = json.loads(rows[1]["detail"])
    assert set(updated["changed"]) == {"role", "active"}


def test_a_patch_that_changes_nothing_writes_no_audit_line(as_role):
    admin = as_role("admin")
    me = auth.find_user("admin@example.test")["id"]
    assert admin.patch(f"/api/users/{me}", json={"role": "admin"}).status_code == 200
    assert admin.patch(f"/api/users/{me}", json={"name": "  "}).status_code == 422
    count = db.conn().execute("SELECT COUNT(*) FROM audit WHERE action = 'user_updated'").fetchone()[0]
    assert count == 0


def test_admin_password_equal_to_the_email_is_422(as_role):
    admin = as_role("admin")
    target = _add(admin, email="same.address@example.test").json()["id"]
    assert admin.post(f"/api/users/{target}/password", json={"password": "Same.Address@example.test"}).status_code == 422
    assert _add(admin, email="other.address@example.test", password="other.address@example.test").status_code == 422


def test_a_change_and_its_audit_line_stand_or_fall_together(as_role, monkeypatch):
    admin = as_role("admin")
    target = _add(admin).json()["id"]
    me = auth.find_user("admin@example.test")["id"]
    old_hash = auth.get_user(target)["password_hash"]

    def broken(*args, **kwargs):
        raise RuntimeError("audit down")

    monkeypatch.setattr(db, "audit", broken)
    quiet = TestClient(admin.app, raise_server_exceptions=False)
    quiet.cookies.update(admin.cookies)
    quiet.headers["X-CSRF-Token"] = admin.headers["X-CSRF-Token"]
    assert quiet.post("/api/users", json={"email": "x@example.test", "name": "X", "role": "viewer",
                                          "password": PW}).status_code == 500
    assert quiet.patch(f"/api/users/{target}", json={"role": "admin", "active": False}).status_code == 500
    assert quiet.post(f"/api/users/{target}/password", json={"password": "another long pw!"}).status_code == 500
    monkeypatch.undo()
    assert auth.find_user("x@example.test") is None
    after = auth.get_user(target)
    assert after["role"] == "reviewer" and after["active"] and after["password_hash"] == old_hash
    assert auth.get_user(me)["active"]


def _start_run_08(client, monkeypatch):
    import time

    monkeypatch.setenv("OCR_ENGINE", "off")  # the scan can't be read, so it waits for a person
    run_id = client.post("/api/runs/sample/08_edge_edited_scan").json()["run_id"]
    for _ in range(200):
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] != "running":
            break
        time.sleep(0.05)
    assert run["pending_kind"] == "internal_review"
    return run_id


def test_review_queue_lists_runs_waiting_on_a_person(as_role, monkeypatch):
    reviewer = as_role("reviewer")
    run_id = _start_run_08(reviewer, monkeypatch)
    queue = reviewer.get("/api/me/dashboard").json()["review_queue"]
    assert run_id in [r["id"] for r in queue]
    listed = next(r for r in reviewer.get("/api/runs").json() if r["id"] == run_id)
    assert next(r for r in queue if r["id"] == run_id).keys() == listed.keys()
    assert as_role("admin").get("/api/me/dashboard").json()["review_queue"]
    assert as_role("viewer").get("/api/me/dashboard").json()["review_queue"] == []
    # leave nothing waiting: close the run so the test ends quietly
    assert reviewer.post(f"/api/runs/{run_id}/review", json={"action": "approve", "note": "Checked by hand.", "reviewer": "Someone"}).status_code == 200


def test_my_actions_are_mine_only(as_role, monkeypatch):
    reviewer = as_role("reviewer")
    run_id = _start_run_08(reviewer, monkeypatch)
    assert reviewer.post(f"/api/runs/{run_id}/review", json={"action": "approve", "note": "Checked by hand.", "reviewer": "Someone"}).status_code == 200
    mine = reviewer.get("/api/me/dashboard").json()["my_actions"]
    assert any(a["action"] == "review_approve" and a["run_id"] == run_id and a["vendor_name"] for a in mine)
    assert set(mine[0]) == {"at", "action", "run_id", "vendor_name"} and len(mine) <= 10
    assert as_role("admin").get("/api/me/dashboard").json()["my_actions"] == [] or all(
        a["run_id"] != run_id for a in as_role("admin").get("/api/me/dashboard").json()["my_actions"])


def test_changing_your_own_password_writes_one_audit_line(api, as_role):
    admin = as_role("admin")
    _add(admin)
    client, _ = _login(api, "new@example.test", PW)
    assert client.post("/api/account/password", json={"current": PW, "new": "brand new long pw"}).status_code == 200
    rows = db.conn().execute("SELECT actor, detail FROM audit WHERE action = 'password_changed'").fetchall()
    assert len(rows) == 1 and rows[0]["actor"] == "new@example.test"
    assert PW not in rows[0]["detail"] and "brand new" not in rows[0]["detail"] and "scrypt" not in rows[0]["detail"]


# ---------------------------------------------------------------- a temporary password must be changed

def test_a_temporary_password_must_be_changed_before_anything_else(api, as_role):
    admin = as_role("admin")
    target = _add(admin).json()["id"]
    client, response = _login(api, "new@example.test", PW)
    assert response.json()["user"]["must_change_password"] is True
    assert client.get("/api/auth/me").json()["user"]["must_change_password"] is True
    for method, path in (("GET", "/api/runs"), ("GET", "/api/me/dashboard"), ("GET", "/api/account/sign-ins"),
                         ("POST", "/api/runs/sample/01_happy_india")):
        blocked = client.request(method, path)
        assert blocked.status_code == 403 and blocked.json()["detail"] == "Choose a new password", path
    assert client.post("/api/account/password", json={"current": PW, "new": "brand new long pw"}).status_code == 200
    assert client.get("/api/auth/me").json()["user"]["must_change_password"] is False
    assert client.get("/api/runs").status_code == 200
    # an admin setting a new password makes it temporary again
    assert admin.post(f"/api/users/{target}/password", json={"password": "another long pw!"}).status_code == 200
    again, _ = _login(api, "new@example.test", "another long pw!")
    assert again.get("/api/runs").json()["detail"] == "Choose a new password"
    assert again.post("/api/auth/logout").status_code == 200


def test_sign_out_everywhere_works_with_a_temporary_password(api, as_role):
    _add(as_role("admin"))
    client, _ = _login(api, "new@example.test", PW)
    assert client.post("/api/auth/logout-all").status_code == 200


def test_demo_accounts_and_an_admin_changing_their_own_password_are_not_forced(api, as_role, monkeypatch):
    monkeypatch.setenv("VO_DEMO_USERS", "1")
    auth.seed_demo_users()
    assert not auth.find_user("viewer@example.test")["must_change_password"]
    admin = as_role("admin")
    me = auth.find_user("admin@example.test")["id"]
    assert admin.post(f"/api/users/{me}/password", json={"password": "my new long pw"}).status_code == 200
    assert admin.get("/api/runs").status_code == 200
