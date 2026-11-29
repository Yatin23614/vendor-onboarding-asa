import re

import pytest

from app import auth


def test_password_is_hashed_and_checked():
    stored = auth.hash_password("correct horse battery")
    assert stored.startswith("scrypt$16384$8$1$") and "correct" not in stored
    assert auth.verify_password("correct horse battery", stored)
    assert not auth.verify_password("correct horse batterz", stored)


def test_hash_format_and_salt():
    stored = auth.hash_password("correct horse battery")
    assert re.fullmatch(r"scrypt\$16384\$8\$1\$[0-9a-f]{32}\$[0-9a-f]{128}", stored)
    assert stored != auth.hash_password("correct horse battery")


def test_password_rules():
    with pytest.raises(auth.AuthError):
        auth.check_password_rules("short", "a@example.test")
    with pytest.raises(auth.AuthError):
        auth.check_password_rules("a@example.test", "a@example.test")
    auth.check_password_rules("twelve chars ok", "a@example.test")


def test_email_is_normalised():
    auth.create_user(" Reviewer@Example.TEST ", "Rae", "reviewer", "a long enough pw")
    assert auth.find_user("reviewer@example.test")["name"] == "Rae"
    with pytest.raises(auth.AuthError, match="already exists"):
        auth.create_user("REVIEWER@example.test", "Other", "viewer", "a long enough pw")


def test_unknown_role_is_refused():
    with pytest.raises(auth.AuthError):
        auth.create_user("x@example.test", "X", "owner", "a long enough pw")


def test_seed_leaves_users_empty_when_demo_mode_is_off(monkeypatch):
    monkeypatch.delenv("VO_DEMO_USERS", raising=False)
    auth.seed_demo_users()
    assert auth.db.conn().execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


def test_demo_users_only_in_demo_mode(monkeypatch):
    auth.seed_demo_users()
    assert auth.find_user("admin@example.test") is None
    monkeypatch.setenv("VO_DEMO_USERS", "1")
    auth.seed_demo_users()
    assert auth.verify_password("demo-password-viewer", auth.find_user("viewer@example.test")["password_hash"])


# ---------------------------------------------------------------- sessions and login

import hashlib  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402
from app.main import app  # noqa: E402


def _login(api, reviewer, password=None):
    return api.post("/api/auth/login", json={"email": reviewer["email"],
                                             "password": password or reviewer["password"]})


def test_login_sets_a_secure_cookie_and_me_returns_the_user(api, reviewer):
    response = _login(api, reviewer)
    assert response.status_code == 200
    flags = response.headers["set-cookie"].lower()
    assert "httponly" in flags and "samesite=lax" in flags
    me = api.get("/api/auth/me").json()
    assert me["user"]["email"] == "rae@example.test" and "password_hash" not in me["user"]
    assert me["csrf"] == response.json()["csrf"]


def test_wrong_password_and_unknown_email_give_the_same_answer(api, reviewer):
    wrong = _login(api, reviewer, "not the password")
    unknown = api.post("/api/auth/login", json={"email": "nobody@example.test", "password": "whatever long"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["detail"] == unknown.json()["detail"] == "Email or password is wrong"


def test_inactive_user_cannot_sign_in_and_is_not_revealed(api, reviewer):
    db.conn().execute("UPDATE users SET active = 0 WHERE id = ?", (reviewer["id"],))
    response = _login(api, reviewer)
    assert response.status_code == 401 and response.json()["detail"] == "Email or password is wrong"


def test_five_failures_lock_the_email_for_15_minutes(api, reviewer, frozen_clock):
    for _ in range(5):
        assert _login(api, reviewer, "wrong wrong wrong").status_code == 401
    locked = _login(api, reviewer)
    assert locked.status_code == 429
    assert locked.json()["detail"] == "Too many failed attempts. Try again in 15 minutes."
    frozen_clock.advance(minutes=10)
    for _ in range(6):  # refused tries are not counted and do not extend the lock
        assert _login(api, reviewer, "wrong wrong wrong").status_code == 429
    frozen_clock.advance(minutes=5, seconds=1)
    assert _login(api, reviewer).status_code == 200


def test_lock_lasts_15_minutes_from_the_failure_that_made_five(api, reviewer, frozen_clock):
    for minute in (0, 3, 6, 9, 12):
        frozen_clock.now = frozen_clock.now.replace(hour=9, minute=0) + __import__("datetime").timedelta(minutes=minute)
        assert _login(api, reviewer, "wrong wrong wrong").status_code == 401
    frozen_clock.now = frozen_clock.now.replace(minute=26, second=59)
    assert _login(api, reviewer).status_code == 429
    frozen_clock.now = frozen_clock.now.replace(minute=27, second=1)
    assert _login(api, reviewer).status_code == 200


def test_old_failures_do_not_start_a_new_lock_after_one_ends(api, reviewer, frozen_clock):
    for _ in range(5):
        _login(api, reviewer, "wrong wrong wrong")
    frozen_clock.advance(minutes=15, seconds=1)
    assert _login(api, reviewer, "wrong wrong wrong").status_code == 401  # one failure, not a lock
    assert _login(api, reviewer).status_code == 200


def test_a_successful_login_resets_the_failure_count(api, reviewer, frozen_clock):
    for _ in range(4):
        _login(api, reviewer, "wrong wrong wrong")
    assert _login(api, reviewer).status_code == 200
    for _ in range(4):
        assert _login(api, reviewer, "wrong wrong wrong").status_code == 401
    assert _login(api, reviewer).status_code == 200


def test_cookie_is_secure_by_default(api, reviewer, monkeypatch):
    monkeypatch.delenv("VO_COOKIE_SECURE")
    assert "secure" in _login(api, reviewer).headers["set-cookie"].lower().split("; ")


def test_session_expires_after_12_idle_hours_and_after_7_days(api, reviewer, frozen_clock):
    _login(api, reviewer)
    frozen_clock.advance(hours=11)
    assert api.get("/api/auth/me").status_code == 200  # activity keeps it alive
    frozen_clock.advance(hours=12, seconds=1)
    assert api.get("/api/auth/me").status_code == 401
    _login(api, reviewer)
    for _ in range(13):  # busy every 11 h (143 h in all): never idle and still inside 7 days
        frozen_clock.advance(hours=11)
        assert api.get("/api/auth/me").status_code == 200
    for _ in range(3):  # 176 h: past 7 days although never idle
        frozen_clock.advance(hours=11)
        status = api.get("/api/auth/me").status_code
    assert status == 401


def test_logout_and_logout_everywhere(api, reviewer):
    other = TestClient(app)
    csrf = _login(api, reviewer).json()["csrf"]
    _login(other, reviewer)
    assert api.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
    assert api.get("/api/auth/me").status_code == 401
    assert other.get("/api/auth/me").status_code == 200
    csrf = _login(api, reviewer).json()["csrf"]
    assert api.post("/api/auth/logout-all", headers={"X-CSRF-Token": csrf}).status_code == 200
    assert api.get("/api/auth/me").status_code == 401 and other.get("/api/auth/me").status_code == 401


def test_deactivated_user_is_signed_out_at_once(api, reviewer):
    _login(api, reviewer)
    db.conn().execute("UPDATE users SET active = 0 WHERE id = ?", (reviewer["id"],))
    assert api.get("/api/auth/me").status_code == 401


def test_unsafe_request_needs_the_csrf_token(api, reviewer):
    csrf = _login(api, reviewer).json()["csrf"]
    missing = api.post("/api/auth/logout")
    assert missing.status_code == 403 and missing.json()["detail"] == "Missing or wrong CSRF token"
    assert api.post("/api/auth/logout", headers={"X-CSRF-Token": "nope"}).status_code == 403
    assert api.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200


def test_no_session_is_401(api):
    response = api.get("/api/auth/me")
    assert response.status_code == 401 and response.json()["detail"] == "Sign in to continue"


def test_the_cookie_holds_a_token_the_database_does_not(api, reviewer):
    _login(api, reviewer)
    token = api.cookies.get("vo_session")
    ids = [r[0] for r in db.conn().execute("SELECT id FROM sessions").fetchall()]
    assert ids == [hashlib.sha256(token.encode()).hexdigest()] and token not in ids


def test_demo_flag_is_open_without_a_session(api, monkeypatch):
    monkeypatch.setenv("VO_DEMO_USERS", "1")
    assert api.get("/api/auth/demo").json() == {"demo": True}
    monkeypatch.delenv("VO_DEMO_USERS")
    assert api.get("/api/auth/demo").json() == {"demo": False}
