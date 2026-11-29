# Login, roles and live-site basics: spec

**Date:** 2026-11-29. **Decided by:** Yatin (owner), answering three questions.

## Why

Today anyone who can reach the app can do everything: submit vendors, approve or reject them, read vendors' bank letters, see the models. A reviewer "signs" a decision by typing any name into a box. A procurement team can't run a live site like that.

## Decisions

1. **Three roles, procurement staff only.** No vendor logins.
   - **Viewer:** reads everything procurement sees (dashboard, runs, documents, models, analytics). Changes nothing.
   - **Reviewer:** everything a viewer can, plus submit vendors, send corrections, and approve or reject runs waiting on review.
   - **Admin:** everything a reviewer can, plus manage users and verify the audit trail.
2. **Email and password**, stored in the app's own database. Passwords hashed with scrypt (Python's standard library, no new dependency). A session cookie, not a token in the browser's storage.
3. **Security basics:** login rate limiting, CSRF protection, security headers, sessions that expire, and "sign out everywhere".
4. **User management page (admin):** add users, change roles, deactivate accounts, set a temporary password.
5. **Account page (everyone):** change your own password; see your recent sign-ins.
6. **Per-user dashboard:** a reviewer sees "waiting for review" first, plus "my recent actions". The audit trail records who did what by their account, not a typed name.

## Exact values

| Setting | Value |
|---|---|
| Session idle timeout | 12 hours without a request |
| Session absolute limit | 7 days, then sign in again |
| Login lockout | 5 failed attempts for one email within 15 minutes: that email is refused for 15 minutes (HTTP 429), even with the right password |
| Password rules | at least 12 characters; not equal to the email |
| Cookie | name `vo_session`; HttpOnly; SameSite=Lax; Secure unless `VO_COOKIE_SECURE=0`; Path=/ |
| CSRF | every POST/PUT/PATCH/DELETE under `/api/` (except login) must send header `X-CSRF-Token` equal to the session's token (from `GET /api/auth/me`) |
| Demo accounts | only when `VO_DEMO_USERS=1`: `admin@example.test`, `reviewer@example.test`, `viewer@example.test`, password `demo-password-<role>` (e.g. `demo-password-admin`). The login page shows them only in demo mode. |
| First admin without demo mode | `python -m scripts.create_user <email> <name> admin` (asks for the password) |

## Out of scope

Vendor logins, single sign-on, email (password reset links, invitations), two-factor sign-in. Each can be added later without changing these decisions.
