# Login, Roles and Live-Site Basics Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Only signed-in procurement staff can use the app, each role can do only what it is allowed to, and every action is recorded under the person's account.

**Architecture:** A new `app/auth.py` owns accounts, password hashing, sessions and the FastAPI dependencies `current_user` / `require_role`. Every existing route gets one of those dependencies, and a new router `app/auth_api.py` serves login, account and user-management endpoints. The React app gets an auth context, a login page and route guards. The server stays the only place permissions are enforced; the UI only hides what a role can't use.

**Tech Stack:** FastAPI dependencies; stdlib `hashlib.scrypt` and `secrets`; SQLite/Postgres through `db.conn()`; React 19 + react-router 7; Playwright for the end-to-end check.

**Spec:** `docs/superpowers/specs/2026-11-29-login-and-roles.md`

## Global Constraints

- Roles are exactly `viewer`, `reviewer`, `admin`, ordered viewer < reviewer < admin.
- Session idle timeout 12 h; absolute limit 7 days.
- Lockout: 5 failed logins for one email within 15 min → that email gets HTTP 429 for 15 min, even with the right password.
- Passwords: at least 12 characters, not equal to the email; scrypt with `n=2**14, r=8, p=1`, 16-byte random salt, stored as `scrypt$16384$8$1$<salt hex>$<hash hex>`.
- Cookie `vo_session`: HttpOnly, SameSite=Lax, Path=/, Secure unless `VO_COOKIE_SECURE=0`. The cookie holds a random token; the database stores only its sha256.
- CSRF: POST/PUT/PATCH/DELETE under `/api/` except `/api/auth/login` need header `X-CSRF-Token` equal to the session's token.
- Demo accounts only when `VO_DEMO_USERS=1`: `<role>@example.test` / `demo-password-<role>`.
- New SQL must pass the suite on SQLite and on Postgres (`VO_DB_URL=postgresql://postgres:postgres@localhost:5432/vo_test`). Never UPDATE or DELETE `audit`. Keep code Python 3.12-compatible.
- Every new table gets a grant in `deploy/postgres-roles.sql`.
- UI (ADR-0004): the login card, users table and account page are content, so solid surfaces; glass only on controls. Check at 380px; run `python3 frontend/scripts/contrast.py` if colours change.
- Error messages never say whether an email exists ("Email or password is wrong").
- All data synthetic: only `@example.test` addresses in seeds, tests and docs.

## Review Focus

1. **A session that ends while a page is open** (expired, signed out elsewhere): the next request gets 401, the app goes to the login page and returns to the same page after signing in. Tested in Task 7 (`e2e_auth.mjs`, "expired session returns to the run").
2. **A deactivated user, or one whose role was lowered, who is still signed in:** the very next request reflects it, because the role is read from the database on every request, never cached in the session. Tested in Task 2 (`test_deactivated_user_is_signed_out_at_once`) and Task 3 (`test_lowered_role_applies_on_next_request`).
3. **The last active admin** must not be able to demote or deactivate themself (nobody could manage users after). Tested in Task 5 (`test_last_admin_cannot_be_removed`).
4. **Email typed differently** (`" Reviewer@Example.TEST "`): the same account signs in; creating a second account that differs only in case is refused. Tested in Task 1 (`test_email_is_normalised`).
5. **The `?next=` return address after login** must be a path inside the app; `//evil.example` or `https://…` goes to the dashboard instead. Tested in Task 7 (`safeNext` unit check in `e2e_auth.mjs`).

---

## File Structure

| File | Responsibility |
|---|---|
| `backend/app/auth.py` (new) | passwords, users, sessions, lockout, `current_user`, `require_role` |
| `backend/app/auth_api.py` (new) | `/api/auth/*`, `/api/account/*`, `/api/users/*`, `/api/me/dashboard` |
| `backend/app/security.py` (new) | security headers middleware |
| `backend/app/db.py` | tables `users`, `sessions`, `login_events` |
| `backend/app/main.py` | role dependency on every route; reviewer and submitter from the session |
| `backend/app/pipeline.py` | `create_run(..., actor)`; `review` takes the user |
| `backend/scripts/create_user.py` (new) | first admin without demo mode |
| `backend/tests/conftest.py` | signed-in admin by default; `as_role` fixture |
| `frontend/src/auth.jsx`, `safeNext.js` (new) | `AuthProvider`, `useAuth`, `RequireRole`; the safe return-address check |
| `frontend/src/api.js` | cookies, CSRF header, 401 → login |
| `frontend/src/pages/Login.jsx`, `Account.jsx`, `Users.jsx` (new) | the three new pages |
| `frontend/src/App.jsx`, `pages/Dashboard.jsx`, `pages/run/Verdict.jsx` | guards, role-aware nav, "my queue", no typed reviewer name |
| `frontend/scripts/e2e_auth.mjs` (new) | browser check of sign-in, roles, expiry |
| `deploy/postgres-roles.sql`, `docker-compose.yml`, `README.md`, `CLAUDE.md`, `docs/adr/0005-login-and-roles.md` | grants, demo env, docs |

---

### Task 1: Accounts and passwords

**Files:**
- Create: `backend/app/auth.py`, `backend/scripts/create_user.py`
- Modify: `backend/app/db.py` (TABLES), `deploy/postgres-roles.sql`
- Test: `backend/tests/test_auth.py`

**Interfaces:**
- Produces:
  - `ROLES = ("viewer", "reviewer", "admin")`
  - `class AuthError(ValueError)`: its message is safe to show the user
  - `normalise_email(email: str) -> str`: strip and lowercase
  - `hash_password(password: str) -> str`, `verify_password(password: str, stored: str) -> bool` (constant-time compare)
  - `check_password_rules(password: str, email: str) -> None` (raises `AuthError`)
  - `create_user(email: str, name: str, role: str, password: str) -> dict`, returning the user dict without `password_hash`; raises `AuthError("An account with this email already exists")`
  - `get_user(user_id: int) -> dict | None`, `find_user(email: str) -> dict | None` (both include `password_hash`)
  - `seed_demo_users() -> None`: when `VO_DEMO_USERS == "1"` and `users` is empty, creates `admin@example.test` "Demo admin", `reviewer@example.test` "Demo reviewer", `viewer@example.test` "Demo viewer"
  - Table `users(id {serial}, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL, role TEXT NOT NULL, password_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, password_changed_at TEXT NOT NULL)`

- [ ] **Step 1: Write the failing tests** in `backend/tests/test_auth.py`

```python
def test_password_is_hashed_and_checked():
    stored = auth.hash_password("correct horse battery")
    assert stored.startswith("scrypt$16384$8$1$") and "correct" not in stored
    assert auth.verify_password("correct horse battery", stored)
    assert not auth.verify_password("correct horse batterz", stored)

def test_password_rules():
    with pytest.raises(auth.AuthError): auth.check_password_rules("short", "a@example.test")
    with pytest.raises(auth.AuthError): auth.check_password_rules("a@example.test", "a@example.test")
    auth.check_password_rules("twelve chars ok", "a@example.test")

def test_email_is_normalised():
    auth.create_user(" Reviewer@Example.TEST ", "Rae", "reviewer", "a long enough pw")
    assert auth.find_user("reviewer@example.test")["name"] == "Rae"
    with pytest.raises(auth.AuthError, match="already exists"):
        auth.create_user("REVIEWER@example.test", "Other", "viewer", "a long enough pw")

def test_unknown_role_is_refused():
    with pytest.raises(auth.AuthError): auth.create_user("x@example.test", "X", "owner", "a long enough pw")

def test_demo_users_only_in_demo_mode(monkeypatch):
    auth.seed_demo_users(); assert auth.find_user("admin@example.test") is None
    monkeypatch.setenv("VO_DEMO_USERS", "1"); auth.seed_demo_users()
    assert auth.verify_password("demo-password-viewer", auth.find_user("viewer@example.test")["password_hash"])
```

- [ ] **Step 2: Run to verify they fail**

Run: `cd backend && ../.venv/bin/python -m pytest -q tests/test_auth.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'app.auth'`

- [ ] **Step 3: Implement** the Interfaces above in `backend/app/auth.py`, the `users` table in `db.TABLES` (with `{serial}`), and `GRANT SELECT, INSERT, UPDATE ON users TO vo_app;` in `deploy/postgres-roles.sql`. A duplicate email: catch the unique-index error from either database and raise `AuthError`. `scripts/create_user.py <email> <name> <role>` reads the password with `getpass` twice and calls `create_user`. Call `seed_demo_users()` at app start-up in `main.py`.

- [ ] **Step 4: Run to verify they pass, on both stores**

Run: `../.venv/bin/python -m pytest -q tests/test_auth.py && VO_DB_URL=postgresql://postgres:postgres@localhost:5432/vo_test ../.venv/bin/python -m pytest -q tests/test_auth.py`
Expected: `5 passed` twice

- [ ] **Step 5: Commit** `feat(auth): user accounts with scrypt passwords and demo seed`

---

### Task 2: Sessions, login, logout and lockout

**Files:**
- Modify: `backend/app/auth.py`, `backend/app/db.py`, `deploy/postgres-roles.sql`, `backend/app/main.py` (include router)
- Create: `backend/app/auth_api.py`
- Test: `backend/tests/test_auth.py`

**Interfaces:**
- Consumes: Task 1.
- Produces:
  - Tables `sessions(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, csrf TEXT NOT NULL, created_at TEXT NOT NULL, last_seen_at TEXT NOT NULL, ip TEXT, user_agent TEXT)`, where `id` is the sha256 of the cookie token; and `login_events(id {serial}, email TEXT NOT NULL, user_id INTEGER, at TEXT NOT NULL, ok INTEGER NOT NULL, ip TEXT, user_agent TEXT)`
  - `auth.login(email, password, ip, user_agent) -> tuple[str, dict]`: (cookie token, user); raises `AuthError("Email or password is wrong")` or `auth.LockedOut` (subclass of `AuthError`, message "Too many failed attempts. Try again in 15 minutes.")
  - `auth.session_user(token: str | None) -> tuple[dict, dict] | None`: (user, session). None if missing, idle more than 12 h, older than 7 days, or the user is inactive. Updates `last_seen_at`.
  - `auth.end_session(token)`, `auth.end_all_sessions(user_id, keep: str | None = None)`
  - `auth.current_user(request: Request) -> dict`: FastAPI dependency; 401 `{"detail": "Sign in to continue"}` when no valid session; 403 `"Missing or wrong CSRF token"` on unsafe methods without the right header. Puts the session on `request.state.session`.
  - Routes in `auth_api.router`: `POST /api/auth/login {email, password}` → sets cookie, returns `{user, csrf}`; `POST /api/auth/logout`; `POST /api/auth/logout-all`; `GET /api/auth/me` → `{user, csrf, demo: bool}` (`demo` is true when `VO_DEMO_USERS=1`)

- [ ] **Step 1: Write the failing tests** (an `api` TestClient fixture with `VO_COOKIE_SECURE=0`, no dependency override)

```python
def test_login_sets_a_secure_cookie_and_me_returns_the_user(api, reviewer): ...
    # cookie flags: "httponly" and "samesite=lax" in set-cookie; /api/auth/me → user.email, csrf
def test_wrong_password_and_unknown_email_give_the_same_answer(api, reviewer): ...
    # both 401, both detail "Email or password is wrong"
def test_five_failures_lock_the_email_for_15_minutes(api, reviewer, frozen_clock): ...
    # 5 × wrong → 6th with the right password is 429; +15 min 1 s → 200
def test_session_expires_after_12_idle_hours_and_after_7_days(api, reviewer, frozen_clock): ...
def test_logout_and_logout_everywhere(api, reviewer): ...
    # two clients signed in; logout-all from one → both 401 on /api/auth/me
def test_deactivated_user_is_signed_out_at_once(api, reviewer): ...
    # set active=0 directly in the db → next /api/auth/me is 401
def test_unsafe_request_needs_the_csrf_token(api, reviewer): ...
    # POST /api/auth/logout without header → 403; with header → 200
def test_the_cookie_holds_a_token_the_database_does_not(api, reviewer): ...
    # sessions.id == sha256(cookie value) and != cookie value
```

`frozen_clock`: monkeypatch `auth._now` (a `datetime`-returning function, the only clock auth uses).

- [ ] **Step 2: Run to verify they fail**: `pytest -q tests/test_auth.py`, expected FAIL (404 on `/api/auth/login`)
- [ ] **Step 3: Implement** the Interfaces. Lockout counts `login_events` rows with `ok=0` for the email since the latest success, within 15 minutes. The token is `secrets.token_urlsafe(32)`; csrf is `secrets.token_urlsafe(24)`. Add `GRANT SELECT, INSERT, UPDATE, DELETE ON sessions TO vo_app; GRANT SELECT, INSERT ON login_events TO vo_app;`.
- [ ] **Step 4: Run on both stores**; expected all of `test_auth.py` passes twice.
- [ ] **Step 5: Commit** `feat(auth): sessions, login lockout, CSRF, sign out everywhere`

---

### Task 3: Roles on every route; actions recorded by account

**Files:**
- Modify: `backend/app/main.py`, `backend/app/pipeline.py`, `backend/tests/conftest.py`, `backend/tests/test_api.py` (review body)
- Test: `backend/tests/test_permissions.py`

**Interfaces:**
- Consumes: `auth.current_user`.
- Produces:
  - `auth.require_role(minimum: str) -> Callable`, a dependency that returns the user, or 403 `"Your role can't do this"`
  - Route rules. Public: `GET /api/health`, `POST /api/auth/login`, the SPA files. **viewer**: every other GET. **reviewer**: `POST /api/runs`, `POST /api/runs/sample/{name}`, `POST /api/runs/{id}/resubmit`, `POST /api/runs/{id}/resubmit-sample`, `POST /api/runs/{id}/review`. **admin**: `GET /api/audit/verify` and everything under `/api/users`.
  - `ReviewIn` loses `reviewer`; the route passes the user. `pipeline.review(run_id, action, user: dict, note)` writes `actor=user["email"]` and `result["review"]["reviewer"] = user["name"]`.
  - `pipeline.create_run(..., actor: str = "system")`: the `submission_received` audit line uses it; routes pass `user["email"]`.
  - `conftest.py`: an autouse fixture sets `app.dependency_overrides[auth.current_user]` to a seeded admin (so existing tests keep working), and a fixture `as_role(role) -> TestClient`, signed in for real as that role with the CSRF header set.

- [ ] **Step 1: Write the failing tests**

```python
ROUTES = [("GET", "/api/runs", "viewer"), ("POST", "/api/runs/sample/01_happy_india", "reviewer"),
          ("POST", "/api/runs/R-X/review", "reviewer"), ("GET", "/api/audit/verify", "admin"),
          ("GET", "/api/models", "viewer"), ("GET", "/api/documents/x", "viewer")]
# /api/users is checked in Task 5, where it is built

@pytest.mark.parametrize("method,path,minimum", ROUTES)
def test_each_route_needs_its_role(as_role, method, path, minimum): ...
    # roles below minimum → 403; at or above → not 401/403

def test_every_api_route_is_covered():
    # walk app.routes: every /api/ route except health and login has current_user or require_role in its dependants
def test_signed_out_gets_401_everywhere_but_health(): ...
def test_review_is_recorded_under_the_signed_in_account(as_role): ...
    # reviewer approves an internal_review run (08_edge_edited_scan) → audit actor "reviewer@example.test",
    # result.review.reviewer == "Demo reviewer"; a "reviewer" field in the body is ignored
def test_lowered_role_applies_on_next_request(as_role): ...
    # reviewer client; set role=viewer in db; next POST /api/runs/sample/... → 403
```

- [ ] **Step 2: Run to verify they fail**: `pytest -q tests/test_permissions.py`
- [ ] **Step 3: Implement**: add `Depends(require_role(...))` to each route in `main.py` as listed, update `ReviewIn`, `pipeline.review` and `create_run`, and update `conftest.py` and the review call in `tests/test_api.py`.
- [ ] **Step 4: Run the whole suite on both stores**: `pytest -q` twice; expected all pass. Then `python -m scripts.compare_read_modes`; expected `9/9 scenarios identical`.
- [ ] **Step 5: Commit** `feat(auth): role checks on every route; actions recorded by account`

---

### Task 4: Security headers

**Files:**
- Create: `backend/app/security.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_web_delivery.py`

**Interfaces:**
- Produces: `security.SecurityHeaders` (ASGI middleware), added in `main.py`. On every response:
  - `Content-Security-Policy: default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'`
  - `X-Content-Type-Options: nosniff`
  - `Referrer-Policy: same-origin`
  - `X-Frame-Options: DENY`
  - `Strict-Transport-Security: max-age=31536000` only when `VO_COOKIE_SECURE` is not `0`
  - `Cache-Control: no-store` on `/api/` responses (they carry personal data)

- [ ] **Step 1: Write the failing tests**: `test_security_headers_on_pages_and_api` (each header above on `/` and `/api/health`); `test_api_answers_are_not_cached`; `test_live_stream_still_streams` (the existing SSE test still passes with the middleware, so the stream isn't buffered).
- [ ] **Step 2: Run, expected FAIL.** **Step 3: Implement.** **Step 4: Run on both stores, expected pass.**
- [ ] **Step 5: Browser check**: build, run the app, open `/runs/<id>` and confirm no CSP errors in the console (`node frontend/scripts/screenshots.cjs` reports console errors). Expected: none.
- [ ] **Step 6: Commit** `feat(security): CSP and security headers; no caching of API answers`

---

### Task 5: User management and the account API

**Files:**
- Modify: `backend/app/auth.py`, `backend/app/auth_api.py`
- Test: `backend/tests/test_users_api.py`

**Interfaces:**
- Produces (admin only unless noted):
  - `GET /api/users` → `[{id, email, name, role, active, created_at, last_sign_in}]`
  - `POST /api/users {email, name, role, password}` → 201 user; 409 on a duplicate email; 422 on password rules
  - `PATCH /api/users/{id} {name?, role?, active?}` → user. Deactivating ends all that user's sessions.
  - `POST /api/users/{id}/password {password}` sets a temporary password and ends their sessions
  - `POST /api/account/password {current, new}` (any role): wrong current → 400 "Your current password is wrong"; success ends every other session of yours (`end_all_sessions(user_id, keep=this session)`)
  - `GET /api/account/sign-ins` (any role) → the last 10 `login_events` for your email: `{at, ok, ip, user_agent}`
  - Every admin change writes an audit line: action `user_created` / `user_updated` / `user_password_set`, actor the admin's email, detail without passwords
  - Rule: the change is refused with 409 "There must always be at least one active admin" if it would leave no active admin

- [ ] **Step 1: Write the failing tests**: `test_admin_adds_a_user_who_can_sign_in`, `test_non_admin_cannot_manage_users` (reviewer → 403), `test_deactivating_signs_the_user_out`, `test_last_admin_cannot_be_removed` (the only admin demotes themself → 409; deactivates themself → 409; with two admins → allowed), `test_changing_your_password_ends_your_other_sessions`, `test_wrong_current_password_is_refused`, `test_sign_ins_list_shows_failures_too`, `test_user_changes_are_in_the_audit_trail_without_passwords` (no detail value contains the password).
- [ ] **Step 2: Run, expected FAIL.** **Step 3: Implement.** **Step 4: Run on both stores, expected pass.**
- [ ] **Step 5: Commit** `feat(users): admin user management, account password and sign-in history`

---

### Task 6: Per-user dashboard data

**Files:**
- Modify: `backend/app/auth_api.py`
- Test: `backend/tests/test_users_api.py`

**Interfaces:**
- Produces: `GET /api/me/dashboard` (any role) →
  `{"review_queue": [run rows], "my_actions": [{at, action, run_id, vendor_name}]}`
  - `review_queue`: runs with `status='pending' AND pending_kind='internal_review' AND superseded_by IS NULL`, oldest first, for reviewer and admin; `[]` for viewer. Run rows have the same fields as `GET /api/runs`.
  - `my_actions`: the last 10 audit lines whose `actor` is the user's email, newest first, joined to `runs.vendor_name`.

- [ ] **Step 1: Write the failing tests**: `test_review_queue_lists_runs_waiting_on_a_person` (run 08 → in the reviewer's queue; the viewer's queue is empty), `test_my_actions_are_mine_only` (a reviewer approves → it appears for them, not for the admin).
- [ ] **Step 2: Run, expected FAIL.** **Step 3: Implement.** **Step 4: Run on both stores, expected pass.**
- [ ] **Step 5: Commit** `feat(dashboard): review queue and my recent actions`

---

### Task 7: Sign-in in the interface

**Files:**
- Create: `frontend/src/auth.jsx`, `frontend/src/safeNext.js`, `frontend/src/pages/Login.jsx`, `frontend/scripts/e2e_auth.mjs`
- Modify: `frontend/src/api.js`, `frontend/src/App.jsx`, `frontend/src/index.css`

**Interfaces:**
- Consumes: Task 2 routes, Task 3 roles.
- Produces:
  - `api.js`: `request()` sends `credentials: 'same-origin'` and `X-CSRF-Token` (from `setCsrf(token)`) on non-GET requests; on 401 it calls the handler registered by `onSignedOut(fn)`. New calls: `api.me()`, `api.login(email, password)`, `api.logout()`, `api.logoutAll()`.
  - `frontend/src/safeNext.js`: `export function safeNext(next)`, a pure module so Node can test it
  - `auth.jsx`: `AuthProvider` (loads `/api/auth/me` once; state `{user, demo, loading}`); `useAuth() -> {user, demo, signIn(email, password), signOut()}`; `<RequireRole min="viewer|reviewer|admin">` (signed out → `/login?next=<path>`; role too low → the "Your role can't open this page" panel); `can(user, minimum) -> bool`. Login uses `safeNext(next: string|null) -> string`, which returns `next` only if it starts with `/` and not `//`, else `/`.
  - `/login` page: email, password, "Sign in" button, error text from the server, and the demo accounts listed with one-tap fill when `demo` is true. Solid card, not glass.
  - `App.jsx`: all routes except `/login` wrapped in `RequireRole`. `/new` needs reviewer, `/users` admin, everything else viewer. Nav hides "New submission" below reviewer and "Users" below admin. The top bar shows the user's name with a menu: Account, Sign out.

- [ ] **Step 1: Write the failing browser check** `frontend/scripts/e2e_auth.mjs` (Playwright, against `http://localhost:8000` started with `VO_DEMO_USERS=1 VO_COOKIE_SECURE=0`):
  - signed out, `/runs/<id>` → lands on `/login?next=/runs/<id>`; sign in as viewer → back on `/runs/<id>`
  - viewer: no "New submission" in the nav; `/new` shows "Your role can't open this page"
  - reviewer: can open `/new`; admin sees "Users"
  - wrong password shows "Email or password is wrong"
  - "expired session returns to the run": delete the session row via `sqlite3` on the app's database, click a stage → login page with `next` set
  - `safeNext('//evil.example') === '/'`, `safeNext('https://evil.example') === '/'`, `safeNext(null) === '/'`, `safeNext('/runs/R-1') === '/runs/R-1'`, checked by importing `../src/safeNext.js` in the script
  - no console errors; no horizontal scroll at 380px on `/login`
- [ ] **Step 2: Run it, expected FAIL** (no `/login` route): `node frontend/scripts/e2e_auth.mjs`
- [ ] **Step 3: Implement** the Interfaces.
- [ ] **Step 4: Build and run the check**: `cd frontend && npm run build && node scripts/e2e_auth.mjs`; expected `all checks passed`. Run `python3 scripts/contrast.py` if any colour token was added.
- [ ] **Step 5: Commit** `feat(ui): sign-in page, route guards and role-aware navigation`

---

### Task 8: Users and Account pages

**Files:**
- Create: `frontend/src/pages/Users.jsx`, `frontend/src/pages/Account.jsx`
- Modify: `frontend/src/App.jsx`, `frontend/src/api.js`, `frontend/src/index.css`, `frontend/scripts/e2e_auth.mjs`

**Interfaces:**
- Consumes: Task 5 routes.
- Produces: `/users` (admin): a table of users with role select, active toggle and "Set temporary password"; an "Add user" form. Server errors are shown next to the control that caused them (e.g. the last-admin 409). `/account`: change-password form (current, new, repeat; the repeat is checked in the browser), "Sign out everywhere", and a recent sign-ins list showing failed attempts in the rejected tone. At 380px the users table becomes stacked rows, like `.runs` on the dashboard.

- [ ] **Step 1: Extend `e2e_auth.mjs`**: the admin adds `new.viewer@example.test`, who can then sign in; the admin can't demote themself when they are the only admin (message shown); "Sign out everywhere" on one page signs out a second browser context; the account page lists a failed attempt.
- [ ] **Step 2: Run, expected FAIL.** **Step 3: Implement.** **Step 4: Build and run, expected pass; check at 380px.**
- [ ] **Step 5: Commit** `feat(ui): user management and account pages`

---

### Task 9: Per-user dashboard, reviewer from the session, docs

**Files:**
- Modify: `frontend/src/pages/Dashboard.jsx`, `frontend/src/pages/run/Verdict.jsx`, `docker-compose.yml`, `README.md`, `CLAUDE.md`, `docs/demo_script.md`
- Create: `docs/adr/0005-login-and-roles.md`

**Interfaces:**
- Consumes: Task 6 `GET /api/me/dashboard`; `useAuth()`.
- Produces:
  - Dashboard: for reviewer and admin, a "Waiting for your review" panel (oldest first, with how long each has waited) above the existing content, and "Your recent actions". The viewer sees neither. The existing visible-tab refresh also reloads this.
  - `Verdict.jsx`: `ReviewForm` drops the "Your name" field and shows "Signed as <name>"; it is hidden for viewers. `VendorFix` is hidden for viewers.
  - `docker-compose.yml`: `VO_DEMO_USERS: "1"` and `VO_COOKIE_SECURE: "0"` for the local demo services, with a comment that a real deployment behind HTTPS leaves both unset.
  - Docs: ADR-0005 (the decisions and why: scrypt over bcrypt, no new dependency; cookie session over JWT, revocable; server-side checks only). README "Signing in" section, CLAUDE.md lines (every new route needs `require_role`; a test in `test_permissions.py`), and the demo script's first step signs in as reviewer.

- [ ] **Step 1: Extend `e2e_auth.mjs`**: as reviewer, run sample `08_edge_edited_scan` → it appears under "Waiting for your review"; approve it from the run page (no name field) → "Your recent actions" lists it and the audit trail shows `reviewer@example.test`; a viewer sees no review form.
- [ ] **Step 2: Run, expected FAIL.** **Step 3: Implement.**
- [ ] **Step 4: Full verification**:
  - `cd backend && ../.venv/bin/python -m pytest -q`, and the same with `VO_DB_URL=…` → all pass on both stores
  - `python -m scripts.compare_read_modes` → `9/9 scenarios identical`
  - `cd frontend && npm run build && node scripts/e2e_auth.mjs` → `all checks passed`
  - `node scripts/screenshots.cjs` → look at light, dark, more-contrast and phone for `/login`, `/users`, `/account` and the dashboard
  - `docker compose up --build`: sign in with a demo account at `http://localhost:8000`
- [ ] **Step 5: Commit** `feat: per-user dashboard; reviewer from the session; docs for sign-in`
