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
    frozen_clock.advance(minutes=20)
    response = api.post("/api/auth/signup", json=_body(email="v5@example.test"))
    assert response.status_code == 429
    # The oldest of the five is 20 minutes old, so a place frees up in 40 minutes.
    assert response.json()["detail"] == "Too many sign-ups from here. Try again in about 40 minutes."
    assert response.headers["Retry-After"] == "2400"
    frozen_clock.advance(minutes=41)
    assert api.post("/api/auth/signup", json=_body(email="v5@example.test")).status_code == 201


def test_failed_signups_do_not_use_up_the_account_limit(api, frozen_clock):
    """Walkthrough 8: typos on a shared office network must not block real vendors."""
    for _ in range(10):
        assert api.post("/api/auth/signup", json=_body(password="short")).status_code == 422
    assert api.post("/api/auth/signup", json=_body()).status_code == 201


def test_signup_attempt_limit_counts_failures_too(api, frozen_clock):
    for _ in range(auth.SIGNUP_ATTEMPT_LIMIT):
        assert api.post("/api/auth/signup", json=_body(password="short")).status_code == 422
    response = api.post("/api/auth/signup", json=_body())
    assert response.status_code == 429
    assert response.json()["detail"] == "Too many sign-ups from here. Try again in about 60 minutes."
    assert auth.find_user("vera@example.test") is None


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
    for _ in range(auth.SIGNUP_ATTEMPT_LIMIT):
        assert api.post("/api/auth/signup", json=_body(password="short")).status_code == 422
    assert api.post("/api/auth/signup", json=_body()).status_code == 429
    assert db.conn().execute("SELECT COUNT(*) FROM signup_attempts").fetchone()[0] == auth.SIGNUP_ATTEMPT_LIMIT
    assert db.conn().execute("SELECT COUNT(*) FROM signups_made").fetchone()[0] == 0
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


# ---------------------------------------------------------------- behind a reverse proxy, and body size

def _ips() -> list:
    return [r[0] for r in db.conn().execute("SELECT ip FROM signup_attempts ORDER BY at").fetchall()]


def test_signup_counts_the_forwarded_address_only_from_a_trusted_proxy():
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    from app.main import app

    trusted = TestClient(ProxyHeadersMiddleware(app, trusted_hosts=["testclient"]))
    response = trusted.post("/api/auth/signup", json=_body(), headers={"X-Forwarded-For": "203.0.113.9"})
    assert response.status_code == 201, response.text
    untrusted = TestClient(ProxyHeadersMiddleware(app, trusted_hosts=["127.0.0.1"]))
    response = untrusted.post("/api/auth/signup", json=_body(email="v2@example.test"),
                              headers={"X-Forwarded-For": "203.0.113.10"})
    assert response.status_code == 201, response.text
    assert _ips() == ["203.0.113.9", "testclient"]


def test_client_ip_helper():
    from types import SimpleNamespace

    from app import auth_api

    assert auth_api.client_ip(SimpleNamespace(client=SimpleNamespace(host="198.51.100.4"))) == "198.51.100.4"
    assert auth_api.client_ip(SimpleNamespace(client=None)) is None


def test_the_image_trusts_forwarded_headers_only_from_the_configured_proxy():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    dockerfile = (root / "Dockerfile").read_text()
    assert "FORWARDED_ALLOW_IPS=127.0.0.1" in dockerfile
    assert '--proxy-headers --forwarded-allow-ips \\"$FORWARDED_ALLOW_IPS\\"' in dockerfile
    readme = (root / "README.md").read_text()
    assert "FORWARDED_ALLOW_IPS" in readme and "Content-Length" in readme
    assert "5 new accounts and 30 tries per IP address" in readme


def test_a_huge_json_body_is_refused_before_it_is_read(api):
    response = api.post("/api/auth/signup", content=b"{" + b" " * (5 * 1024 * 1024) + b"}",
                        headers={"content-type": "application/json"})
    assert response.status_code == 413
    assert response.json() == {"detail": "This request is too large."}
    assert db.conn().execute("SELECT COUNT(*) FROM signup_attempts").fetchone()[0] == 0
    assert api.post("/api/auth/signup", json=_body()).status_code == 201  # a normal sign-up still works


def test_a_streamed_json_body_stops_being_read_past_the_limit():
    import asyncio

    from app.upload_guard import UploadGuard

    reached, sent = [], []

    async def app(scope, receive, send):
        while True:
            message = await receive()
            if not message.get("more_body"):
                break
        reached.append(True)

    pulls = 0

    async def receive():
        nonlocal pulls
        pulls += 1
        return {"type": "http.request", "body": b"x" * 16 * 1024, "more_body": pulls < 320}  # 5 MB in all

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": "/api/auth/signup",
             "headers": [(b"content-type", b"application/json")]}
    asyncio.run(UploadGuard(app)(scope, receive, send))
    assert sent[0]["status"] == 413 and not reached
    assert pulls <= 6  # stopped just past 64 KB, not after 5 MB


def test_json_at_the_limit_still_goes_through():
    import asyncio

    from app.upload_guard import MAX_JSON_BYTES, UploadGuard

    got = []

    async def app(scope, receive, send):
        got.append(await receive())

    async def receive():
        return {"type": "http.request", "body": b"x" * MAX_JSON_BYTES, "more_body": False}

    async def send(message):
        raise AssertionError("the guard answered")

    scope = {"type": "http", "method": "POST", "path": "/api/x",
             "headers": [(b"content-type", b"application/json"), (b"content-length", str(MAX_JSON_BYTES).encode())]}
    asyncio.run(UploadGuard(app)(scope, receive, send))
    assert len(got[0]["body"]) == MAX_JSON_BYTES == 64 * 1024


def test_parallel_signups_from_one_address_make_at_most_the_limit(monkeypatch):
    """Final review I1: the account limit is checked and taken in the same transaction as the new account, so
    sign-ups sent at the same moment can't all see "0 made" and pass."""
    import threading
    import time

    shape_ok = auth._email_shape_ok

    def slowly(email):
        time.sleep(0.2)  # the slow work between the first check and the new account: where the race was
        return shape_ok(email)

    monkeypatch.setattr(auth, "_email_shape_ok", slowly)

    n = auth.SIGNUP_LIMIT + 7
    barrier = threading.Barrier(n)
    outcomes = []

    def one(i):
        barrier.wait()
        try:
            auth.signup("Vera", "Vera Supplies", f"race{i}@example.test", "a long enough pw", "203.0.113.9", "t")
            outcomes.append("made")
        except auth.TooManySignups:
            outcomes.append("refused")
        except Exception as error:  # noqa: BLE001 - any other outcome fails the test below
            outcomes.append(repr(error))

    threads = [threading.Thread(target=one, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(set(outcomes)) == ["made", "refused"], outcomes
    assert outcomes.count("made") == auth.SIGNUP_LIMIT
    c = db.conn()
    assert c.execute("SELECT COUNT(*) FROM signups_made").fetchone()[0] == auth.SIGNUP_LIMIT
    assert c.execute("SELECT COUNT(*) FROM users WHERE email LIKE 'race%'").fetchone()[0] == auth.SIGNUP_LIMIT


def test_the_readme_upgrade_note_names_the_sign_up_tables():
    """Final review M6: an operator on a limited Postgres role must run scripts.migrate and postgres-roles.sql,
    or sign-up fails; the note says which new tables need it."""
    from pathlib import Path

    readme = (Path(__file__).resolve().parents[2] / "README.md").read_text()
    note = readme[readme.index("**Upgrading a Postgres database.**"):][:1200]
    assert "`signups_made`" in note and "`login_events_ip`" in note
