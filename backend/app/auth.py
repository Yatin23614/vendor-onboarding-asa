"""Accounts and passwords. Passwords are stored only as salted scrypt hashes.

Messages in `AuthError` are safe to show to the person using the app.
"""

import datetime
import hashlib
import hmac
import logging
import os
import secrets
import sqlite3

from fastapi import Depends, HTTPException, Request

from app import db

log = logging.getLogger(__name__)

ROLES = ("viewer", "reviewer", "admin")  # the staff ladder
VENDOR = "vendor"  # a separate kind of account, outside the ladder
ALL_ROLES = ROLES + (VENDOR,)
# Sign-up limits per address and hour: SIGNUP_LIMIT accounts made (it stops account farming), and a generous
# SIGNUP_ATTEMPT_LIMIT on every try, failed ones included (it stops hammering). Typos alone never use up the first.
SIGNUP_LIMIT = 5
SIGNUP_ATTEMPT_LIMIT = 30
SIGNUP_WINDOW = datetime.timedelta(hours=1)
MIN_PASSWORD_LENGTH = 12
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 16384, 8, 1

DEMO_USERS = (
    ("admin", "Demo admin"),
    ("reviewer", "Demo reviewer"),
    ("viewer", "Demo viewer"),
    (VENDOR, "Demo vendor"),
)
DEMO_VENDOR_COMPANY = "Demo Vendor Pvt Ltd"
DEMO_EMAILS = frozenset(f"{role}@example.test" for role, _ in DEMO_USERS)


IDLE_LIMIT = datetime.timedelta(hours=12)
SESSION_LIMIT = datetime.timedelta(days=7)
LOCK_WINDOW = datetime.timedelta(minutes=15)
MAX_FAILURES = 5
# Per address (security M1): more than this many failed sign-ins from one address within the window, on any
# emails, and that address is refused for a while. It slows password spraying and makes locking out many
# accounts cost many addresses. The per-email lock above still holds whatever the address.
IP_WINDOW = datetime.timedelta(minutes=10)
IP_MAX_FAILURES = 20
TOO_MANY_FROM_ADDRESS = "Too many failed sign-ins from your network. Try again in 10 minutes."
COOKIE_NAME = "vo_session"
CSRF_HEADER = "x-csrf-token"
_BAD_LOGIN = "Email or password is wrong"
CHOOSE_NEW_PASSWORD = "Choose a new password"
# The only routes open while a password an admin set is still in use (users.must_change_password).
OPEN_WHILE_TEMPORARY = frozenset({"/api/auth/me", "/api/auth/logout", "/api/auth/logout-all",
                                  "/api/account/password"})


class AuthError(ValueError):
    """A refusal whose message is safe to show to the user."""


class LastAdmin(AuthError):
    """The change would leave no active admin."""


class TooManySignups(AuthError):
    """Too many sign-ups (or attempts) from this address. `retry_after` is in seconds."""

    def __init__(self, message: str, retry_after: int):
        super().__init__(message)
        self.retry_after = retry_after


def _wait_words(seconds: int) -> str:
    minutes = max(1, -(-seconds // 60))
    return "about a minute" if minutes == 1 else f"about {minutes} minutes"


class LockedOut(AuthError):
    """Too many failed sign-ins for this email (or, TooManyFromAddress, from this address)."""


class TooManyFromAddress(LockedOut):
    """Too many failed sign-ins from this address, whatever the emails."""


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


# Checked against when the email is unknown, so that answer takes as long as a real check.
_DUMMY_HASH = hash_password("not a real password")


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


def create_user(email: str, name: str, role: str, password: str, *, actor: str, must_change: bool = False,
                company_name: str | None = None, signup: bool = False, before_insert=None) -> dict:
    """The audit line (by `actor`) is written in the same transaction as the new account.
    `must_change`: the password is temporary (an admin chose it), see OPEN_WHILE_TEMPORARY.
    `signup`: the person made the account themselves; the line is `user_signed_up`, by the new email.
    `before_insert(c)`: runs first inside that transaction (the sign-up limit); what it raises undoes it all.
    The password is hashed (slow) before the transaction, so no lock is held while it runs."""
    email = normalise_email(email)
    if role not in ALL_ROLES:
        raise AuthError("Unknown role")
    if not email or not name.strip():
        raise AuthError("An email address and a name are needed")
    company = (company_name or "").strip() or None
    if role == VENDOR and company is None:
        raise AuthError("A company name is needed")
    if role != VENDOR:
        company = None
    check_password_rules(password, email)
    hashed = hash_password(password)
    now = _stamp(_now())
    try:
        with db.transaction() as c:
            if before_insert is not None:
                before_insert(c)
            c.execute(
                "INSERT INTO users (email, name, role, password_hash, active, created_at, password_changed_at, "
                "must_change_password, company_name) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?)",
                (email, name.strip(), role, hashed, now, now, 1 if must_change else 0, company),
            )
            if signup:
                db.audit(None, "user_signed_up", email, email=email, company_name=company)
            else:
                db.audit(None, "user_created", actor, email=email, role=role)
    except Exception as error:
        if _is_duplicate(error):
            raise AuthError("An account with this email already exists") from error
        raise
    user = dict(find_user(email))
    user.pop("password_hash")
    return user


def _has_control_chars(*values: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for value in values for ch in value)


def _email_shape_ok(email: str) -> bool:
    local, at, domain = email.partition("@")
    return bool(local) and bool(at) and "@" not in domain and "." in domain and not domain.startswith(".") \
        and not domain.endswith(".") and not any(ch.isspace() for ch in email)


def _signup_limits(c, ip: str | None, now: datetime.datetime, tables) -> None:
    """Refuse (TooManySignups) when `ip` is at a limit in the last hour. Holds the sign-up lock (7705 in Postgres;
    SQLite's BEGIN IMMEDIATE already lets one writer through) until the caller's transaction ends."""
    if isinstance(c, db.PgConnection):
        c.raw.execute("SELECT pg_advisory_xact_lock(7705)")
    since = _stamp(now - SIGNUP_WINDOW)
    for table, limit in tables:
        rows = c.execute(f"SELECT at FROM {table} WHERE ip IS NOT DISTINCT FROM ? AND at > ? ORDER BY at",
                         (ip, since)).fetchall()
        if len(rows) >= limit:
            # The window frees a place when the oldest counted row in it is an hour old.
            free_at = datetime.datetime.fromisoformat(rows[len(rows) - limit][0]) + SIGNUP_WINDOW
            wait = max(60, int((free_at - now).total_seconds()))
            raise TooManySignups(f"Too many sign-ups from here. Try again in {_wait_words(wait)}.", wait)


def signup(name: str, company_name: str, email: str, password: str, ip: str | None,
           user_agent: str | None) -> tuple[str, dict]:
    """A vendor makes their own account and is signed in. Returns (cookie token, user).

    Per address and hour: at most SIGNUP_LIMIT accounts made (signups_made), and at most SIGNUP_ATTEMPT_LIMIT
    attempts of any outcome (signup_attempts). The attempt is recorded in its own step, so a refused sign-up still
    counts toward the second limit. Refused (429) ones are not recorded. The refusal says when to try again.

    The account limit is checked again, and its signups_made row written, in the same transaction as the new
    account (final review I1): parallel sign-ups can't all pass the first check during the slow hashing, and a
    sign-up that fails (a duplicate email) leaves no signups_made row behind."""
    now = _now()
    with db.transaction() as c:
        old = _stamp(now - datetime.timedelta(days=1))
        _signup_limits(c, ip, now, (("signups_made", SIGNUP_LIMIT), ("signup_attempts", SIGNUP_ATTEMPT_LIMIT)))
        c.execute("DELETE FROM signup_attempts WHERE at < ?", (old,))
        c.execute("DELETE FROM signups_made WHERE at < ?", (old,))
        c.execute("INSERT INTO signup_attempts (ip, at) VALUES (?, ?)", (ip, _stamp(now)))
    if _has_control_chars(name, company_name, email):
        raise AuthError("Names and email addresses can't contain control characters")
    if not name.strip():
        raise AuthError("A name is needed")
    if not company_name.strip():
        raise AuthError("A company name is needed")
    if not _email_shape_ok(normalise_email(email)):
        raise AuthError("Enter a valid email address.")
    if not demo_mode() and normalise_email(email) in DEMO_EMAILS:
        raise AuthError("An account with this email already exists")  # same words as a real duplicate

    def take_a_place(c):
        _signup_limits(c, ip, now, (("signups_made", SIGNUP_LIMIT),))
        c.execute("INSERT INTO signups_made (ip, at) VALUES (?, ?)", (ip, _stamp(now)))

    user = create_user(email, name, VENDOR, password, actor=normalise_email(email), company_name=company_name,
                       signup=True, before_insert=take_a_place)
    return _open_session(user, ip, user_agent), _safe(user)


def get_user(user_id: int) -> dict | None:
    row = db.conn().execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def find_user(email: str) -> dict | None:
    row = db.conn().execute("SELECT * FROM users WHERE email = ?", (normalise_email(email),)).fetchone()
    return dict(row) if row else None


_PUBLIC = "id, email, name, role, active, created_at, company_name"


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
    # `locked`: signed-in is refused for this email right now, so the Users page can offer "Unlock".
    return [{**_public(r, r["last_sign_in"]), "locked": _locked(r["email"])} for r in rows]


def public_user(user_id: int) -> dict | None:
    return next((u for u in list_users() if u["id"] == user_id), None)


def update_user(user_id: int, name: str | None = None, role: str | None = None,
                active: bool | None = None, *, actor: str) -> tuple[dict, dict] | None:
    """Apply the changes; returns (user, what changed) or None if there is no such user.

    The last-admin check, the write and the audit line (by `actor`) share one transaction, so two changes
    cannot both pass the check and a change never exists without its audit line."""
    if role is not None and role not in ALL_ROLES:
        raise AuthError("Unknown role")
    if name is not None and not name.strip():
        raise AuthError("A name is needed")
    with db.transaction() as c:
        if db.url():
            c.raw.execute("SELECT pg_advisory_xact_lock(7703)")  # one admin change at a time
        row = c.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            return None
        if role is not None and (role == VENDOR) != (row["role"] == VENDOR):
            raise AuthError("Vendor accounts can't become staff accounts")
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
                c.execute("DELETE FROM password_resets WHERE user_id = ?", (user_id,))
            db.audit(None, "user_updated", actor, email=row["email"], changed=changed)
    return public_user(user_id), changed


def set_password(user_id: int, password: str, *, actor: str, keep: str | None = None, must_change: bool = False,
                 action: str = "user_password_set") -> dict | None:
    """Set a new password and end the user's sessions (except `keep`, a cookie token). None if no such user.

    Failed sign-ins from before the change stop counting, so a new password also lifts a lock.
    `must_change`: the password is temporary (an admin chose it for someone else)."""
    user = get_user(user_id)
    if user is None:
        return None
    check_password_rules(password, user["email"])
    with db.transaction():
        db.conn().execute(
            "UPDATE users SET password_hash = ?, password_changed_at = ?, must_change_password = ? WHERE id = ?",
            (hash_password(password), _stamp(_now()), 1 if must_change else 0, user_id))
        end_all_sessions(user_id, keep=keep)
        db.conn().execute("DELETE FROM password_resets WHERE user_id = ?", (user_id,))
        db.audit(None, action, actor, email=user["email"])
    return user


def change_own_password(user: dict, current: str, new: str, keep: str | None) -> None:
    full = get_user(user["id"])
    if full is None or not verify_password(current, full["password_hash"]):
        raise AuthError("Your current password is wrong")
    set_password(user["id"], new, actor=full["email"], keep=keep, action="password_changed")


def unlock(email: str, *, actor: str) -> bool:
    """Lift a sign-in lock: failures before now stop counting. The history stays (an ok=2 marker row).
    The per-address block is lifted too for each address this email failed from within IP_WINDOW (one ok=2 row
    per address): those addresses' earlier failures, on any email, stop counting. False if there is no account
    with this email."""
    email = normalise_email(email)
    user = find_user(email)
    if user is None:
        return False
    now = _stamp(_now())
    with db.transaction() as c:
        addresses = [r[0] for r in c.execute(
            "SELECT DISTINCT ip FROM login_events WHERE email = ? AND ok = 0 AND ip IS NOT NULL AND at >= ? "
            "ORDER BY ip", (email, _stamp(_now() - IP_WINDOW))).fetchall()]
        for ip in [None, *addresses]:
            c.execute("INSERT INTO login_events (email, user_id, at, ok, ip, user_agent) VALUES (?, ?, ?, 2, ?, ?)",
                      (email, user["id"], now, ip, f"unlocked by {actor}"))
        db.audit(None, "login_unlocked", actor, email=email)
    return True


def sign_ins(email: str, limit: int = 10) -> list[dict]:
    rows = db.conn().execute(
        "SELECT at, ok, ip, user_agent FROM login_events WHERE email = ? AND ok IN (0, 1) ORDER BY id DESC LIMIT ?",
        (normalise_email(email), limit),
    ).fetchall()
    return [{"at": r["at"], "ok": bool(r["ok"]), "ip": r["ip"], "user_agent": r["user_agent"]} for r in rows]


def seed_demo_users() -> None:
    """Demo mode only (VO_DEMO_USERS=1). All demo accounts go into an empty users table; into a table
    that has users, only the demo vendor is added if missing (databases made before vendors existed)."""
    if os.environ.get("VO_DEMO_USERS") != "1":
        return
    demo_users = DEMO_USERS
    if db.conn().execute("SELECT COUNT(*) FROM users").fetchone()[0]:
        if find_user(f"{VENDOR}@example.test") is not None:
            return
        demo_users = tuple(d for d in DEMO_USERS if d[0] == VENDOR)
    for role, name in demo_users:
        create_user(f"{role}@example.test", name, role, f"demo-password-{role}", actor="demo-seed",
                    company_name=DEMO_VENDOR_COMPANY if role == VENDOR else None)


def seed_admin_from_env() -> None:
    """For hosts with no shell (a free web service): VO_ADMIN_EMAIL and VO_ADMIN_PASSWORD make one admin at start-up.
    It does nothing when either is missing or the account already exists, and a bad password is logged, not fatal.
    Set both as secret environment variables on the host; never commit them."""
    email, password = os.environ.get("VO_ADMIN_EMAIL"), os.environ.get("VO_ADMIN_PASSWORD")
    if not email or not password or find_user(email) is not None:
        return
    try:
        create_user(email, os.environ.get("VO_ADMIN_NAME") or "Admin", "admin", password, actor="env-seed")
    except AuthError as error:
        logging.getLogger(__name__).warning("VO_ADMIN_EMAIL was not made an account: %s", error)


def demo_mode() -> bool:
    return os.environ.get("VO_DEMO_USERS") == "1"


DEMO_MODE_WARNING = (
    "\n" + "!" * 78 + "\n"
    "!!  DEMO MODE IS ON (VO_DEMO_USERS=1). Demo accounts with PUBLIC passwords can sign in, sample vendors\n"
    "!!  can be run and approved, and outside checks give made-up answers. Never use this on a real site:\n"
    "!!  unset VO_DEMO_USERS (and VO_COOKIE_SECURE=0) for anything but your own machine.\n"
    + "!" * 78)


def warn_about_demo_accounts() -> None:
    """At start-up: a loud warning while demo mode is on (security M4); outside it, a note about demo
    accounts left in the database, which can't sign in (see login)."""
    if demo_mode():
        log.warning(DEMO_MODE_WARNING)
        if os.environ.get("VO_COOKIE_SECURE") == "0":
            log.warning("VO_COOKIE_SECURE=0: the sign-in cookie is also sent over plain http. Local use only.")
        return
    marks = ", ".join("?" for _ in DEMO_EMAILS)
    found = [r[0] for r in db.conn().execute(
        f"SELECT email FROM users WHERE email IN ({marks}) ORDER BY email", tuple(sorted(DEMO_EMAILS))).fetchall()]
    if found:
        log.warning("Demo accounts are in the database but demo mode is off (VO_DEMO_USERS is not 1), so they "
                    "can't sign in: %s. Deactivate them on the Users page.", ", ".join(found))


# ---------------------------------------------------------------- sessions

def _now() -> datetime.datetime:
    """The only clock auth uses, so tests can freeze it."""
    return datetime.datetime.now(datetime.timezone.utc)


def _stamp(moment: datetime.datetime) -> str:
    return moment.isoformat(timespec="milliseconds")


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _locked(email: str) -> bool:
    """Locked from the failure that makes 5 within 15 minutes until 15 minutes after it.

    Only failures since the latest success or unlock, and since the last password change, count.
    After a lock, counting starts again from zero.
    """
    rows = db.conn().execute(
        "SELECT at FROM login_events WHERE email = ? AND ok = 0 "
        "AND id > COALESCE((SELECT MAX(id) FROM login_events WHERE email = ? AND ok != 0), 0) "
        "ORDER BY id",
        (email, email),
    ).fetchall()
    changed = db.conn().execute("SELECT password_changed_at FROM users WHERE email = ?", (email,)).fetchone()
    since = datetime.datetime.fromisoformat(changed[0]) if changed else None
    streak: list[datetime.datetime] = []
    lock_until = None
    for row in rows:
        moment = datetime.datetime.fromisoformat(row["at"])
        if since is not None and moment < since:
            continue
        streak = [t for t in streak if moment - t <= LOCK_WINDOW] + [moment]
        if len(streak) >= MAX_FAILURES:
            lock_until, streak = moment + LOCK_WINDOW, []
    return lock_until is not None and _now() < lock_until


def _address_blocked(c, ip: str | None) -> bool:
    """IP_MAX_FAILURES failed sign-ins (any emails) from `ip` within IP_WINDOW, since the last admin unlock that
    cleared this address (an ok=2 row with this ip, see `unlock`). Refused tries are not recorded, so the block
    ends IP_WINDOW after the failures that caused it. `ip` is auth_api.client_ip, the same as the sign-up limit."""
    if not ip:
        return False
    since = _stamp(_now() - IP_WINDOW)
    failures = c.execute(
        "SELECT COUNT(*) FROM login_events WHERE ip = ? AND ok = 0 AND at >= ? "
        "AND id > COALESCE((SELECT MAX(id) FROM login_events WHERE ip = ? AND ok = 2), 0)",
        (ip, since, ip)).fetchone()[0]
    if failures >= IP_MAX_FAILURES:
        # Behind a proxy that is not in FORWARDED_ALLOW_IPS every visitor shares the proxy's address, and this
        # block would then refuse everyone (final review M3).
        log.warning("Sign-ins from %s are blocked: %d failures in %d minutes. If this is your reverse proxy's "
                    "address, set FORWARDED_ALLOW_IPS to it.", ip, failures, int(IP_WINDOW.total_seconds() // 60))
        return True
    return False


def _start_attempt(email: str, ip: str | None, user_agent: str | None) -> int:
    """Check the lock and record the attempt as a failure, as one step per email; returns the row's id.

    Done before the (slow) password check, so parallel tries can't all pass the lock check first:
    SQLite's BEGIN IMMEDIATE and a per-email advisory lock in Postgres let one attempt through at a time.
    Refused attempts are not recorded and do not extend the lock (Ruling C)."""
    with db.transaction() as c:
        if isinstance(c, db.PgConnection):
            c.raw.execute("SELECT pg_advisory_xact_lock(7704, hashtext(%s))", (email,))
        if _address_blocked(c, ip):
            raise TooManyFromAddress(TOO_MANY_FROM_ADDRESS)
        if _locked(email):
            raise LockedOut("Too many failed attempts. Try again in 15 minutes.")
        user = c.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        return c.execute(
            "INSERT INTO login_events (email, user_id, at, ok, ip, user_agent) VALUES (?, ?, ?, 0, ?, ?) RETURNING id",
            (email, user[0] if user else None, _stamp(_now()), ip, user_agent),
        ).fetchone()[0]


def login(email: str, password: str, ip: str | None, user_agent: str | None) -> tuple[str, dict]:
    """Returns (cookie token, user). Wrong password, unknown email, inactive user and a demo account
    outside demo mode all look the same."""
    email = normalise_email(email)
    attempt = _start_attempt(email, ip, user_agent)
    user = find_user(email)
    if user is None:
        verify_password(password, _DUMMY_HASH)  # spend the same time as a real check
        good = False
    else:
        good = (verify_password(password, user["password_hash"]) and bool(user["active"])
                and (demo_mode() or email not in DEMO_EMAILS))
    if not good:
        raise AuthError(_BAD_LOGIN)
    return _open_session(user, ip, user_agent, attempt=attempt), _safe(user)


def _open_session(user: dict, ip: str | None, user_agent: str | None, attempt: int | None = None) -> str:
    """Start a session; returns the cookie token. `attempt`: the login_events row to mark as signed in."""
    token = secrets.token_urlsafe(32)
    stamp = _stamp(_now())
    with db.transaction() as c:
        if attempt is not None:
            c.execute("UPDATE login_events SET ok = 1 WHERE id = ?", (attempt,))
        c.execute(
            "INSERT INTO sessions (id, user_id, csrf, created_at, last_seen_at, ip, user_agent) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (_hash_token(token), user["id"], secrets.token_urlsafe(24), stamp, stamp, ip, user_agent),
        )
    return token


def _safe(user: dict) -> dict:
    user = dict(user)
    user.pop("password_hash", None)
    user["must_change_password"] = bool(user.get("must_change_password"))
    return user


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
    return _safe(user), session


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
    if user["must_change_password"] and request.scope["path"] not in OPEN_WHILE_TEMPORARY:
        raise HTTPException(403, CHOOSE_NEW_PASSWORD)
    request.state.session = session
    return user


def require_role(minimum: str):
    """FastAPI dependency factory: the signed-in user if their role is at least `minimum`, else 403.
    Builds on current_user, so the session and CSRF checks still apply."""
    if minimum not in ROLES:
        raise ValueError(f"Unknown role: {minimum}")

    def check(user: dict = Depends(current_user)) -> dict:
        if user["role"] not in ROLES or ROLES.index(user["role"]) < ROLES.index(minimum):
            raise HTTPException(403, "Your role can't do this")
        return user

    return check


def require_vendor(user: dict = Depends(current_user)) -> dict:
    """FastAPI dependency: the signed-in vendor, or 403. Staff are refused here, as vendors are by require_role."""
    if user["role"] != VENDOR:
        raise HTTPException(403, "Your role can't do this")
    return user
