"""Accounts and passwords. Passwords are stored only as salted scrypt hashes.

Messages in `AuthError` are safe to show to the person using the app.
"""

import base64
import hashlib
import hmac
import os
import secrets
import sqlite3

from app import db

ROLES = ("viewer", "reviewer", "admin")
MIN_PASSWORD_LENGTH = 12
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 16384, 8, 1

DEMO_USERS = (
    ("admin", "Demo admin"),
    ("reviewer", "Demo reviewer"),
    ("viewer", "Demo viewer"),
)


class AuthError(ValueError):
    """A refusal whose message is safe to show to the user."""


def normalise_email(email: str) -> str:
    return email.strip().lower()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P)
    return "$".join(["scrypt", str(_SCRYPT_N), str(_SCRYPT_R), str(_SCRYPT_P),
                     base64.b64encode(salt).decode(), base64.b64encode(digest).decode()])


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt),
                                n=int(n), r=int(r), p=int(p), dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def check_password_rules(password: str, email: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AuthError(f"The password must be at least {MIN_PASSWORD_LENGTH} characters long")
    if password.lower() == normalise_email(email):
        raise AuthError("The password must not be the same as the email address")


def _is_duplicate(error: Exception) -> bool:
    if isinstance(error, sqlite3.IntegrityError):
        return True
    if db.url():
        import psycopg.errors

        return isinstance(error, psycopg.errors.UniqueViolation)
    return False


def create_user(email: str, name: str, role: str, password: str) -> dict:
    email = normalise_email(email)
    if role not in ROLES:
        raise AuthError("Unknown role")
    if not email or not name.strip():
        raise AuthError("An email address and a name are needed")
    check_password_rules(password, email)
    now = db.now()
    try:
        db.conn().execute(
            "INSERT INTO users (email, name, role, password_hash, active, created_at, password_changed_at) "
            "VALUES (?, ?, ?, ?, 1, ?, ?)",
            (email, name.strip(), role, hash_password(password), now, now),
        )
    except Exception as error:
        if _is_duplicate(error):
            raise AuthError("An account with this email already exists") from error
        raise
    user = dict(find_user(email))
    user.pop("password_hash")
    return user


def get_user(user_id: int) -> dict | None:
    row = db.conn().execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def find_user(email: str) -> dict | None:
    row = db.conn().execute("SELECT * FROM users WHERE email = ?", (normalise_email(email),)).fetchone()
    return dict(row) if row else None


def seed_demo_users() -> None:
    """Demo mode only (VO_DEMO_USERS=1), and only into an empty users table."""
    if os.environ.get("VO_DEMO_USERS") != "1":
        return
    if db.conn().execute("SELECT COUNT(*) FROM users").fetchone()[0]:
        return
    for role, name in DEMO_USERS:
        create_user(f"{role}@example.test", name, role, f"demo-password-{role}")
