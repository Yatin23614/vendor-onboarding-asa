import json

import pytest
from fastapi.testclient import TestClient

from app import auth, db

GOOD = {"name": "Vera Vendor", "company_name": "Vera Supplies Pvt Ltd", "email": "vera@example.test",
        "password": "a long enough pw"}


def _body(**changes):
    return {**GOOD, **changes}


def test_signup_creates_a_signed_in_vendor(api):
    response = api.post("/api/auth/signup", json=_body(email=" Vera@Example.TEST ", name="  Vera Vendor "))
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["csrf"] and data["user"]["role"] == "vendor" and data["user"]["email"] == "vera@example.test"
    assert data["user"]["company_name"] == "Vera Supplies Pvt Ltd" and data["user"]["name"] == "Vera Vendor"
    assert "password_hash" not in data["user"]
    assert not data["user"]["must_change_password"]  # Ruling P: they chose their own password
    me = api.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["user"]["role"] == "vendor"
    row = db.conn().execute("SELECT actor, detail FROM audit WHERE action = 'user_signed_up'").fetchone()
    assert row["actor"] == "vera@example.test"
    assert json.loads(row["detail"]) == {"email": "vera@example.test", "company_name": "Vera Supplies Pvt Ltd"}
    assert "long enough" not in row["detail"] and "password" not in row["detail"]


@pytest.mark.parametrize("changes", [{"password": "elevenchars"}, {"password": "vera@example.test"},
                                     {"name": "   "}, {"company_name": ""}, {"email": "  "}])
def test_signup_password_rules(api, changes):
    response = api.post("/api/auth/signup", json=_body(**changes))
    assert response.status_code == 422, response.text
    assert db.conn().execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


def test_signup_duplicate_email(api):
    assert api.post("/api/auth/signup", json=_body()).status_code == 201
    response = TestClient(api.app).post("/api/auth/signup", json=_body(email="VERA@example.test"))
    assert response.status_code == 409
    assert response.json()["detail"] == "An account with this email already exists. Sign in instead."


def test_signup_limit_per_ip(api, frozen_clock):
    for i in range(5):
        assert api.post("/api/auth/signup", json=_body(email=f"v{i}@example.test")).status_code == 201
    response = api.post("/api/auth/signup", json=_body(email="v5@example.test"))
    assert response.status_code == 429
    assert response.json()["detail"] == "Too many sign-ups from here. Try again later."
    frozen_clock.advance(minutes=61)
    assert api.post("/api/auth/signup", json=_body(email="v5@example.test")).status_code == 201


def test_signup_limit_counts_failures_too(api, frozen_clock):
    for _ in range(5):
        assert api.post("/api/auth/signup", json=_body(password="short")).status_code == 422
    assert api.post("/api/auth/signup", json=_body()).status_code == 429


def test_signup_can_be_turned_off(api, monkeypatch):
    monkeypatch.setenv("VO_VENDOR_SIGNUP", "0")
    assert api.post("/api/auth/signup", json=_body()).status_code == 404
    assert auth.find_user("vera@example.test") is None


def test_vendor_is_refused_on_staff_routes(as_role):
    vendor = as_role("vendor")
    for method, path in [("GET", "/api/runs"), ("GET", "/api/users"), ("POST", "/api/runs/sample/01_happy_india"),
                         ("GET", "/api/me/dashboard")]:
        response = vendor.request(method, path)
        assert response.status_code == 403, (path, response.text)
        assert response.json()["detail"] == "Your role can't do this"
    assert vendor.get("/api/auth/me").json()["user"]["role"] == "vendor"
    assert vendor.get("/api/account/sign-ins").status_code == 200


def test_vendor_cannot_become_staff(as_role):
    admin = as_role("admin")
    vendor = auth.create_user("vi@example.test", "Vi", "vendor", "a long enough pw", actor="test",
                              company_name="Vi Ltd")
    staff = auth.create_user("st@example.test", "St", "viewer", "a long enough pw", actor="test")
    for user_id, role in [(vendor["id"], "reviewer"), (staff["id"], "vendor")]:
        response = admin.patch(f"/api/users/{user_id}", json={"role": role})
        assert response.status_code == 422, response.text
        assert response.json()["detail"] == "Vendor accounts can't become staff accounts"
    assert admin.patch(f"/api/users/{vendor['id']}", json={"role": "vendor", "name": "Vi V"}).status_code == 200


def test_user_list_has_vendors_with_company(as_role):
    admin = as_role("admin")
    as_role("vendor")
    rows = {u["email"]: u for u in admin.get("/api/users").json()}
    assert rows["vendor@example.test"]["role"] == "vendor"
    assert rows["vendor@example.test"]["company_name"] == "Demo Vendor Pvt Ltd"
    assert rows["admin@example.test"]["company_name"] is None


def test_demo_vendor_only_in_demo_mode(api, monkeypatch):
    monkeypatch.delenv("VO_DEMO_USERS", raising=False)
    auth.seed_demo_users()
    assert auth.find_user("vendor@example.test") is None
    # a demo vendor left in the database cannot sign in outside demo mode
    auth.create_user("vendor@example.test", "Demo vendor", "vendor", "demo-password-vendor", actor="test",
                     company_name="Demo Vendor Pvt Ltd")
    refused = api.post("/api/auth/login", json={"email": "vendor@example.test", "password": "demo-password-vendor"})
    assert refused.status_code == 401
    monkeypatch.setenv("VO_DEMO_USERS", "1")
    ok = api.post("/api/auth/login", json={"email": "vendor@example.test", "password": "demo-password-vendor"})
    assert ok.status_code == 200 and ok.json()["user"]["role"] == "vendor"


def test_seed_makes_the_demo_vendor(monkeypatch):
    monkeypatch.setenv("VO_DEMO_USERS", "1")
    auth.seed_demo_users()
    user = auth.find_user("vendor@example.test")
    assert user["role"] == "vendor" and user["company_name"] == "Demo Vendor Pvt Ltd"
    assert auth.verify_password("demo-password-vendor", user["password_hash"])


def test_old_users_table_gets_the_company_column(tmp_path):
    import sqlite3

    c = sqlite3.connect(tmp_path / "old.db")
    c.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT)")
    db._add_missing_user_columns(c, {"id", "email", "must_change_password"})
    assert "company_name" in {r[1] for r in c.execute("PRAGMA table_info(users)")}


@pytest.mark.parametrize("field,value", [("email", "a" * 190 + "@example.test"), ("name", "n" * 121),
                                         ("company_name", "c" * 121), ("password", "p" * 257)])
def test_signup_oversize_fields(api, field, value):
    assert api.post("/api/auth/signup", json=_body(**{field: value})).status_code == 422


def test_login_oversize_fields(api):
    assert api.post("/api/auth/login", json={"email": "a" * 201, "password": "x"}).status_code == 422
    assert api.post("/api/auth/login", json={"email": "a@example.test", "password": "x" * 257}).status_code == 422


@pytest.mark.parametrize("field", ["name", "company_name", "email"])
@pytest.mark.parametrize("bad", ["\x00", "\x1f", "\x7f"])
def test_signup_control_characters(api, field, bad):
    value = {"name": f"Vera{bad}", "company_name": f"Co{bad}", "email": f"ve{bad}ra@example.test"}[field]
    response = api.post("/api/auth/signup", json=_body(**{field: value}))
    assert response.status_code == 422, response.text
    assert db.conn().execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


@pytest.mark.parametrize("email", ["nobody", "@example.test", "a@b", "a@@example.test", "a@example.", "a b@example.test"])
def test_signup_bad_email(api, email):
    response = api.post("/api/auth/signup", json=_body(email=email))
    assert response.status_code == 422
    assert response.json()["detail"] == "Enter a valid email address."


def test_refused_signup_writes_no_attempt_row_and_failed_one_no_audit(api, frozen_clock):
    for _ in range(5):
        assert api.post("/api/auth/signup", json=_body(password="short")).status_code == 422
    assert api.post("/api/auth/signup", json=_body()).status_code == 429
    assert db.conn().execute("SELECT COUNT(*) FROM signup_attempts").fetchone()[0] == 5
    assert db.conn().execute("SELECT COUNT(*) FROM audit WHERE action = 'user_signed_up'").fetchone()[0] == 0


def test_demo_vendor_is_added_to_an_existing_demo_database(monkeypatch):
    auth.create_user("someone@example.test", "Someone", "viewer", "a long enough pw", actor="test")
    monkeypatch.setenv("VO_DEMO_USERS", "1")
    auth.seed_demo_users()
    assert auth.find_user("vendor@example.test")["company_name"] == "Demo Vendor Pvt Ltd"
    assert auth.find_user("admin@example.test") is None  # the rest is still seeded only into an empty table
    auth.seed_demo_users()  # again: nothing changes
    assert db.conn().execute("SELECT COUNT(*) FROM users WHERE role = 'vendor'").fetchone()[0] == 1


def test_signup_refuses_demo_emails_outside_demo_mode(api, monkeypatch):
    monkeypatch.delenv("VO_DEMO_USERS", raising=False)
    response = api.post("/api/auth/signup", json=_body(email="vendor@example.test"))
    assert response.status_code == 409
    assert response.json()["detail"] == "An account with this email already exists. Sign in instead."
    assert auth.find_user("vendor@example.test") is None


def test_422_bodies_do_not_echo_what_was_sent(api):
    secret = "s3cret-" + "p" * 293
    assert len(secret) == 300
    for path, body in [("/api/auth/signup", _body(password=secret)),
                       ("/api/auth/login", {"email": "a@example.test", "password": secret})]:
        response = api.post(path, json=body)
        assert response.status_code == 422
        assert secret not in response.text and "s3cret" not in response.text
        detail = response.json()["detail"]
        assert detail and all(set(e) <= {"loc", "msg", "type"} and e["msg"] for e in detail)


def test_length_errors_are_not_counted_but_bad_characters_and_emails_are(api):
    for _ in range(3):
        assert api.post("/api/auth/signup", json=_body(password="p" * 300)).status_code == 422
    assert db.conn().execute("SELECT COUNT(*) FROM signup_attempts").fetchone()[0] == 0
    api.post("/api/auth/signup", json=_body(name="a\x00"))
    api.post("/api/auth/signup", json=_body(email="nobody"))
    assert db.conn().execute("SELECT COUNT(*) FROM signup_attempts").fetchone()[0] == 2
