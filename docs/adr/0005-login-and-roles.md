# ADR-0005: Sign-in with three roles, checked on the server

**Status:** Accepted (built 2026-11-29)
**Date:** 2026-11-29
**Deciders:** Yatin (owner)
**Superseded in part by ADR-0006: vendor logins.**

## Context

Until now anyone who could reach the app could do everything: submit vendors, approve or reject them, read vendors' bank letters, see the models. A reviewer "signed" a decision by typing any name into a box, so the audit trail could not be trusted. A procurement team can't run a live site like that.

Constraints:
- Only procurement staff use the app. Vendors never sign in (they get emails).
- The case study must still run with one command and no extra services.
- Keep dependencies few. Every new package is something to keep patched.
- The app must work on SQLite and on Postgres.

## Decision

**Three roles, each one a step up from the last.** Viewer reads. Reviewer also submits vendors, sends corrections, and approves or rejects. Admin also manages users and verifies the audit trail. No vendor logins.

**Passwords are hashed with scrypt, from Python's standard library.** Settings: n=2**14, r=8, p=1. A password needs at least 12 characters and can't equal the email.

**A cookie session, not a token kept in the browser.** The cookie is `vo_session`: HttpOnly (page scripts can't read it), SameSite=Lax, and Secure unless `VO_COOKIE_SECURE=0` is set for plain-http demos. It holds a random value. The database stores only a hash of that value, so a copy of the database can't be used to sign in. A session ends after 12 hours without use, or 7 days at most. "Sign out everywhere", a password change and a deactivated account all end sessions at once.

**Every route is checked on the server.** Each route names the lowest role that may use it (`require_role`), and a test file (`tests/test_permissions.py`) tries every route as every role. The screens hide buttons a role can't use, but that is only politeness: the server is the guard.

**Basic protections on a live site.** A five-failure lockout per email for 15 minutes (the same answer for a wrong password and an unknown email, so it can't be used to find accounts). The lock check and the record of each attempt happen as one step per email, so many tries at once still record only five failures. Failures from before a password change don't count, so an admin setting a new password lifts a lock; `python -m scripts.unlock <email>` lifts one from the command line. A CSRF header on every change request. Security headers, including a content security policy.

**Temporary passwords are temporary.** A password an admin chooses for someone else must be changed by that person before anything else works: until then every route except "who am I", sign out and the password change answers 403.

**The audit trail names the account.** The reviewer on a decision comes from the session. Any name sent in the request is ignored.

**Demo accounts are opt-in.** `VO_DEMO_USERS=1` creates `admin@`, `reviewer@` and `viewer@example.test` with a published password. Docker Compose sets it for local use. A real site turns it off and creates the first admin with `python -m scripts.create_user`. With demo mode off, those three emails can't sign in even if they are still in the database, and the app logs a warning at start-up.

## Options considered

### Option A: bcrypt or argon2 for passwords
Both are good. Argon2 is the newer choice.
**Cons:** each needs a new package, with compiled code to install and keep patched. scrypt is just as hard to attack with graphics cards, and it ships with Python. **Not chosen**, because a standard-library option is strong enough here.

### Option B: tokens (JWT) kept in the browser
**Pros:** no session table.
**Cons:** a token can't be cancelled before it expires, so "sign out everywhere" and "deactivate this person now" would not really work. A token in browser storage can also be stolen by any script that runs on the page. **Not chosen.**

### Option C: Cookie session with a stored hash (chosen)
**Pros:** can be cancelled at once; the browser never exposes it to page scripts; no new dependency.
**Cons:** one database read per request (small), and it needs the CSRF header because browsers send cookies automatically.

### Option D: Single sign-on through the company's identity system
**Pros:** no passwords to look after.
**Cons:** needs an outside service this case study doesn't have. It can be added later without changing the roles or the checks. **Left for later.**

### Option E: Hide screens in the UI only
**Cons:** anyone can call the API directly. **Rejected.** The UI follows the rules; it doesn't enforce them.

## Consequences

- Easier: a decision can be traced to a real account. A person who leaves is deactivated and signed out at once.
- Easier to review: one list of routes and roles, tested in one file.
- Harder: every new route needs a role and a test. That rule is in `CLAUDE.md`.
- Harder: local demos need the two demo settings. Docker Compose sets them.
- Not included, on purpose: vendor logins, single sign-on, emailed password reset links and invitations, two-step sign-in. Each can be added later without changing these decisions. Until email exists, an admin sets a temporary password.
