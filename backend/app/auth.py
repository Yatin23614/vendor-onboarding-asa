"""Accounts and passwords. Passwords are stored only as salted scrypt hashes.

Messages in `AuthError` are safe to show to the person using the app.
"""

import datetime
import hashlib
import hmac
import os
import secrets
import sqlite3

from fastapi import Depends, HTTPException, Request

from app import db

ROLES = ("viewer", "reviewer", "admin")
MIN_PASSWORD_LENGTH = 12
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 16384, 8, 1

DEMO_USERS = (
    ("admin", "Demo admin"),
    ("reviewer", "Demo reviewer"),
    ("viewer", "Demo viewer"),
)


IDLE_LIMIT = datetime.timedelta(hours=12)
SESSION_LIMIT = datetime.timedelta(days=7)
LOCK_WINDOW = datetime.timedelta(minutes=15)
MAX_FAILURES = 5
COOKIE_NAME = "vo_session"
CSRF_HEADER = "x-csrf-token"
_BAD_LOGIN = "Email or password is wrong"


class AuthError(ValueError):
    """A refusal whose message is safe to show to the user."""


class LastAdmin(AuthError):
    """The change would leave no active admin."""


class LockedOut(AuthError):
    """Too many failed sign-ins for this email."""


def normalise_email(email: str) -> str:
    return email.strip().lower()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P)
    return "$".join(["scrypt", str(_SCRYPT_N), str(_SCRYPT_R), str(_SCRYPT_P),
                     salt.hex(), digest.hex()])


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = bytes.fromhex(digest)
        actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt),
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


def create_user(email: str, name: str, role: str, password: str, actor: str | None = None) -> dict:
    """With `actor`, the audit line is written in the same transaction as the new account."""
    email = normalise_email(email)
    if role not in ROLES:
        raise AuthError("Unknown role")
    if not email or not name.strip():
        raise AuthError("An email address and a name are needed")
    check_password_rules(password, email)
    now = db.now()
    try:
        with db.transaction() as c:
            c.execute(
                "INSERT INTO users (email, name, role, password_hash, active, created_at, password_changed_at) "
                "VALUES (?, ?, ?, ?, 1, ?, ?)",
                (email, name.strip(), role, hash_password(password), now, now),
            )
            if actor:
                db.audit(None, "user_created", actor, email=email, role=role)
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


_PUBLIC = "id, email, name, role, active, created_at"


def _public(row, last_sign_in: str | None) -> dict:
    user = dict(row)
    user["active"] = bool(user["active"])
    user["last_sign_in"] = last_sign_in
    return user


def list_users() -> list[dict]:
    rows = db.conn().execute(
        f"SELECT {_PUBLIC}, (SELECT MAX(l.at) FROM login_events l WHERE l.email = users.email AND l.ok = 1) "
        "AS last_sign_in FROM users ORDER BY id"
    ).fetchall()
    return [_public(r, r["last_sign_in"]) for r in rows]


def public_user(user_id: int) -> dict | None:
    return next((u for u in list_users() if u["id"] == user_id), None)


def update_user(user_id: int, name: str | None = None, role: str | None = None,
                active: bool | None = None, actor: str | None = None) -> tuple[dict, dict] | None:
    """Apply the changes; returns (user, what changed) or None if there is no such user.

    The last-admin check, the write and (with `actor`) the audit line share one transaction, so two changes
    cannot both pass the check and a change never exists without its audit line."""
    if role is not None and role not in ROLES:
        raise AuthError("Unknown role")
    if name is not None and not name.strip():
        raise AuthError("A name is needed")
    with db.transaction() as c:
        if db.url():
            c.raw.execute("SELECT pg_advisory_xact_lock(7703)")  # one admin change at a time
        row = c.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            return None
        new = {"name": name.strip() if name is not None else row["name"],
               "role": role if role is not None else row["role"],
               "active": (1 if active else 0) if active is not None else row["active"]}
        was_admin = row["role"] == "admin" and row["active"]
        still_admin = new["role"] == "admin" and new["active"]
        if was_admin and not still_admin:
            others = c.execute("SELECT COUNT(*) FROM users WHERE role = 'admin' AND active = 1 AND id != ?",
                               (user_id,)).fetchone()[0]
            if not others:
                raise LastAdmin("There must always be at least one active admin")
        changed = {k: (bool(v) if k == "active" else v) for k, v in new.items()
                   if v != row[k]}
        if changed:
            c.execute("UPDATE users SET name = ?, role = ?, active = ? WHERE id = ?",
                      (new["name"], new["role"], new["active"], user_id))
            if not new["active"]:
                c.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            if actor:
                db.audit(None, "user_updated", actor, email=row["email"], changed=changed)
    return public_user(user_id), changed


def set_password(user_id: int, password: str, keep: str | None = None, actor: str | None = None) -> dict | None:
    """Set a new password and end the user's sessions (except `keep`, a cookie token). None if no such user."""
    user = get_user(user_id)
    if user is None:
        return None
    check_password_rules(password, user["email"])
    with db.transaction():
        db.conn().execute("UPDATE users SET password_hash = ?, password_changed_at = ? WHERE id = ?",
                          (hash_password(password), db.now(), user_id))
        end_all_sessions(user_id, keep=keep)
        if actor:
            db.audit(None, "user_password_set", actor, email=user["email"])
    return user


def change_own_password(user: dict, current: str, new: str, keep: str | None) -> None:
    full = get_user(user["id"])
    if full is None or not verify_password(current, full["password_hash"]):
        raise AuthError("Your current password is wrong")
    set_password(user["id"], new, keep=keep)


def sign_ins(email: str, limit: int = 10) -> list[dict]:
    rows = db.conn().execute(
        "SELECT at, ok, ip, user_agent FROM login_events WHERE email = ? ORDER BY id DESC LIMIT ?",
        (normalise_email(email), limit),
    ).fetchall()
    return [{"at": r["at"], "ok": bool(r["ok"]), "ip": r["ip"], "user_agent": r["user_agent"]} for r in rows]


def seed_demo_users() -> None:
    """Demo mode only (VO_DEMO_USERS=1), and only into an empty users table."""
    if os.environ.get("VO_DEMO_USERS") != "1":
        return
    if db.conn().execute("SELECT COUNT(*) FROM users").fetchone()[0]:
        return
    for role, name in DEMO_USERS:
        create_user(f"{role}@example.test", name, role, f"demo-password-{role}")


# ---------------------------------------------------------------- sessions

def _now() -> datetime.datetime:
    """The only clock auth uses, so tests can freeze it."""
    return datetime.datetime.now(datetime.timezone.utc)


def _stamp(moment: datetime.datetime) -> str:
    return moment.isoformat(timespec="milliseconds")


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


_dummy_hash: str | None = None


def _locked(email: str) -> bool:
    """Locked from the failure that makes 5 within 15 minutes until 15 minutes after it.

    Only failures since the latest success count. After a lock, counting starts again from zero.
    """
    rows = db.conn().execute(
        "SELECT at FROM login_events WHERE email = ? AND ok = 0 "
        "AND id > COALESCE((SELECT MAX(id) FROM login_events WHERE email = ? AND ok = 1), 0) "
        "ORDER BY id",
        (email, email),
    ).fetchall()
    streak: list[datetime.datetime] = []
    lock_until = None
    for row in rows:
        moment = datetime.datetime.fromisoformat(row["at"])
        streak = [t for t in streak if moment - t <= LOCK_WINDOW] + [moment]
        if len(streak) >= MAX_FAILURES:
            lock_until, streak = moment + LOCK_WINDOW, []
    return lock_until is not None and _now() < lock_until


def _record(email: str, user_id: int | None, ok: bool, ip: str | None, user_agent: str | None) -> None:
    db.conn().execute(
        "INSERT INTO login_events (email, user_id, at, ok, ip, user_agent) VALUES (?, ?, ?, ?, ?, ?)",
        (email, user_id, _stamp(_now()), 1 if ok else 0, ip, user_agent),
    )


def login(email: str, password: str, ip: str | None, user_agent: str | None) -> tuple[str, dict]:
    """Returns (cookie token, user). Wrong password, unknown email and inactive user look the same."""
    global _dummy_hash
    email = normalise_email(email)
    if _locked(email):  # refused attempts are not counted and do not extend the lock
        raise LockedOut("Too many failed attempts. Try again in 15 minutes.")
    user = find_user(email)
    if user is None:
        if _dummy_hash is None:
            _dummy_hash = hash_password("not a real password")
        verify_password(password, _dummy_hash)  # spend the same time as a real check
        good = False
    else:
        good = verify_password(password, user["password_hash"]) and bool(user["active"])
    if not good:
        _record(email, user["id"] if user else None, False, ip, user_agent)
        raise AuthError(_BAD_LOGIN)
    token = secrets.token_urlsafe(32)
    stamp = _stamp(_now())
    with db.transaction() as c:
        _record(email, user["id"], True, ip, user_agent)
        c.execute(
            "INSERT INTO sessions (id, user_id, csrf, created_at, last_seen_at, ip, user_agent) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (_hash_token(token), user["id"], secrets.token_urlsafe(24), stamp, stamp, ip, user_agent),
        )
    user = dict(user)
    user.pop("password_hash")
    return token, user


def session_user(token: str | None) -> tuple[dict, dict] | None:
    if not token:
        return None
    sid = _hash_token(token)
    row = db.conn().execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
    if row is None:
        return None
    session = dict(row)
    now = _now()
    too_old = now - datetime.datetime.fromisoformat(session["created_at"]) > SESSION_LIMIT
    idle = now - datetime.datetime.fromisoformat(session["last_seen_at"]) > IDLE_LIMIT
    user = get_user(session["user_id"])
    if too_old or idle or user is None or not user["active"]:
        db.conn().execute("DELETE FROM sessions WHERE id = ?", (sid,))
        return None
    session["last_seen_at"] = _stamp(now)
    db.conn().execute("UPDATE sessions SET last_seen_at = ? WHERE id = ?", (session["last_seen_at"], sid))
    user.pop("password_hash")
    return user, session


def end_session(token: str | None) -> None:
    if token:
        db.conn().execute("DELETE FROM sessions WHERE id = ?", (_hash_token(token),))


def end_all_sessions(user_id: int, keep: str | None = None) -> None:
    if keep:
        db.conn().execute("DELETE FROM sessions WHERE user_id = ? AND id != ?", (user_id, _hash_token(keep)))
    else:
        db.conn().execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def current_user(request: Request) -> dict:
    """FastAPI dependency: the signed-in user, or 401. Unsafe methods also need the CSRF header."""
    found = session_user(request.cookies.get(COOKIE_NAME))
    if found is None:
        raise HTTPException(401, "Sign in to continue")
    user, session = found
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        sent = request.headers.get(CSRF_HEADER, "")
        if not hmac.compare_digest(sent.encode(), session["csrf"].encode()):
            raise HTTPException(403, "Missing or wrong CSRF token")
    request.state.session = session
    return user


def require_role(minimum: str):
    """FastAPI dependency factory: the signed-in user if their role is at least `minimum`, else 403.
    Builds on current_user, so the session and CSRF checks still apply."""
    if minimum not in ROLES:
        raise ValueError(f"Unknown role: {minimum}")

    def check(user: dict = Depends(current_user)) -> dict:
        if ROLES.index(user["role"]) < ROLES.index(minimum):
            raise HTTPException(403, "Your role can't do this")
        return user

    return check
