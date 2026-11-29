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
