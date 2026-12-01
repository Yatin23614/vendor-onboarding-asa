# Phase 2: Real-data checks, drafts, bank changes, reminders — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the vendor product ready to go live: free real-world checks, drafts saved on the server, two-person bank-detail changes, document expiry reminders, and two hardening fixes.

**Architecture:**
- A new package `backend/app/verify/` holds one small client per free service. Each returns a `Verdict` of facts, and `checks.check_external` turns verdicts into check rows that can only be passed, review or skipped.
- The pipeline fetches verdicts (I/O) before the risk stage, so the rules stay pure.
- Drafts, bank changes and reminders are new tables, each with its own module and routes. They follow the existing patterns:
  - `db.transaction()` for the writes of one decision;
  - an audit line for each action;
  - `require_vendor` or `require_role` on every route, with a row in `tests/test_permissions.py`.

**Tech Stack:** Python 3.12, FastAPI, httpx (already a dependency, used by `llm.py`), SQLite/Postgres via `db.conn()`, React 19 + Vite.

**Spec:** `docs/superpowers/specs/2026-12-01-phase2-verifiers-drafts-bank-changes.md`

## Global Constraints

- Verifier outcomes are exactly `confirmed`, `not_found`, `unknown`. `unknown` covers a timeout, 5xx, 429, 401 or 403, VIES `MS_UNAVAILABLE` or `MS_MAX_CONCURRENT_REQ`, and a missing key. It never fails a check.
- External check rows are only `passed`, `review` or `skipped`, never a blocker or fixable. Review reasons:
  - not found: "<Service> has no record of <id>."
  - could not reach: "We couldn't reach <Service> just now. A reviewer should check it by hand."
  - name differs: "<Service> holds <id> under '<name>', not '<legal>'."
  - not active: "<Service> lists <id> as <status>."
- Service names in reasons: "EU VIES", "Companies House", "GLEIF", "IFSC directory".
- `VO_VERIFIERS` is `off` | `live` | `fake`:
  - default `off` when `VO_LLM=off`, otherwise `live`;
  - docker-compose sets `VO_VERIFIERS: ${VO_VERIFIERS:-live}`.
- Calls: 5 s timeout, 1 retry, at most 4 at once per process.
- Cache: 24 h for `confirmed` and `not_found`; `unknown` is never cached. Rows older than 90 days are deleted by `send_reminders`.
- Only business identifiers leave the server, never a person's name, an email or a bank account number.
- Drafts:
  - one per vendor account, with a 32 KB body cap;
  - deleted after 30 days, or when a submission is sent (in the same transaction);
  - no files.
- Bank changes:
  - statuses `blocked`, `needs_vendor`, `awaiting_first`, `awaiting_second`, `applied`, `rejected`;
  - two different staff users with role reviewer or above;
  - the first approver must send `called_vendor: true`;
  - at most 1 open request per vendor record, and 3 requests per vendor account per day.
- Bank-change vendor words, exactly: "Received", "Being checked", "We need something from you", "Changed", "Not changed".
- Reminders: thresholds `30`, `7`, `0` days. The kinds are `insurance` (`expiry_date`) and `bank_letter` (`letter_date` + 365 days). The key (vendor_id, kind, threshold) is unique.
- Project rules (CLAUDE.md):
  - SQL in SQLite style via `db.conn().execute`, passing on SQLite AND Postgres;
  - never UPDATE or DELETE `audit`;
  - writes of one decision in `db.transaction()`;
  - Python 3.12;
  - glass only on controls;
  - check at 380px;
  - only `@example.test` addresses and made-up companies;
  - every new route has a role dependency and a row in `tests/test_permissions.py`;
  - vendor text never says why a fraud or sanctions check failed;
  - Pip's banned words never reach a vendor.
- Tests never call the real services. Use `httpx.MockTransport` or `VO_VERIFIERS=fake`. One opt-in live smoke test is marked `@pytest.mark.live` and skipped unless `VO_LIVE_TESTS=1`.

## Review Focus

1. **A service down mid-run (timeout or 503):** the run must still finish, going to review, never error or reject. Test in Task 3.
2. **A vendor saves a draft, then submits from another tab:** the draft must be gone, and a stale autosave must not re-create it after the submit. Test in Task 4 (a PUT after the submit returns 409 if the draft's `base_updated_at` is older than the last submit).
3. **The same reviewer clicks "approve" then "confirm" in two tabs:** the second click must be refused (409), and the bank details must be unchanged. Test in Task 5.
4. **Two reviewers confirm at the same moment:** only one applies; the other gets 409. Conditional `UPDATE ... WHERE status='awaiting_second'`. Test in Task 5.
5. **The reminder job runs twice in one day:** no duplicate emails. Test in Task 7.

---

### Task 1: Hardening carried over (Rulings AO, AP)

**Files:**
- Modify: `backend/app/pipeline.py` (`_put_upload`, `_remove_unreferenced`, `create_run`), `backend/app/upload_guard.py`
- Test: `backend/tests/test_portal.py`, `backend/tests/test_upload_guard.py` (create if missing)

**Interfaces:**
- Produces: `upload_guard.UPLOAD_PATHS`, a tuple of path regexes. Task 5 adds `/api/portal/bank-changes` to it.

- [ ] Step 1, write the failing tests:
  - `test_cleanup_keeps_a_key_another_request_is_storing`: hold the key in flight from a second simulated request, then fail the first run. `files.exists(key)` is still True.
  - `test_form_content_type_on_a_json_route_is_capped_at_64kb`: a 200 KB body with `multipart/form-data` to `/api/auth/signup` returns 413.
  - `test_upload_routes_still_take_large_forms`: a 2 MB PDF to `/api/portal/runs` is accepted, as before.
- [ ] Step 2: run them and see them fail.
- [ ] Step 3: implement.
  - A module-level `_in_flight: collections.Counter` under `threading.Lock`.
  - `_put_upload` increments. `create_run` decrements in `finally`.
  - `_remove_unreferenced` skips keys whose count is > 0.
  - The guard applies the form limit only when the path matches `UPLOAD_PATHS`, and the 64 KB limit otherwise.
- [ ] Step 4: `cd backend && ../.venv/bin/python -m pytest -q tests/test_portal.py tests/test_upload_guard.py` passes, and so does the full suite.
- [ ] Step 5: commit `fix: keep in-flight files during cleanup; form limit only on upload routes`.

### Task 2: Verifier clients

**Files:**
- Create:
  - `backend/app/verify/__init__.py`;
  - `backend/app/verify/base.py`;
  - `backend/app/verify/vies.py`, `companies_house.py`, `gleif.py`, `ifsc.py`;
  - `backend/app/verify/fake.py`.
- Modify: `backend/app/db.py` (the `verifications` table).
- Test: `backend/tests/test_verify.py`

**Interfaces:**
- Produces:
  - `@dataclass Verdict(service: str, key: str, outcome: Literal["confirmed","not_found","unknown"], name: str | None = None, status: str | None = None, detail: dict = {}, checked_at: str = "")`.
  - `verify.mode() -> str` (`off` | `live` | `fake`).
  - `verify.lookup(service: str, key: str, *, conn=None) -> Verdict`. It checks the cache, calls the service, and stores the result unless it is unknown. Services: `"vies"` (key `"DE123456789"`, with the country prefix), `"companies_house"` (key: the 8-character company number), `"gleif"` (key: the 20-character LEI) and `"ifsc"` (key: the 11-character IFSC).
  - `verify.last_outcomes() -> dict[str, dict]` gives, for each service, the last outcome and when it happened (for `/api/verifiers`).
  - Table `verifications(service TEXT, key TEXT, outcome TEXT, name TEXT, status TEXT, detail TEXT, checked_at TEXT, PRIMARY KEY(service, key))`.
- How each service's answer maps to a verdict:
  - **VIES:** POST `{"countryCode":"DE","vatNumber":"123456789"}`. `valid: true` gives confirmed, with the name if it is not "---". `valid: false` gives not_found. A body `errorWrappers`/`userError` in {`MS_UNAVAILABLE`, `MS_MAX_CONCURRENT_REQ`, `SERVICE_UNAVAILABLE`, `TIMEOUT`, `GLOBAL_MAX_CONCURRENT_REQ`} gives unknown.
  - **Companies House:** 200 gives confirmed (name `company_name`, status `company_status`). 404 gives not_found. 401, 403, 429 and 5xx give unknown. The proxy adds the key, so the code sends no auth header and needs no env var.
  - **GLEIF:** `GET /api/v1/lei-records/{lei}`. 200 gives confirmed (name `data.attributes.entity.legalName.name`, status `data.attributes.registration.status`). 404 gives not_found.
  - **IFSC:** 200 gives confirmed (name = `BANK + " – " + BRANCH`). 404 gives not_found.
  - **Anything else** (a timeout, a connection error, or JSON that is not what we expect) gives unknown.

- [ ] Step 1, write the failing tests with `httpx.MockTransport`. Cover each mapping above per service, plus:
  - `test_unknown_is_never_cached`;
  - `test_confirmed_is_cached_24h` (a second lookup makes no call; at 25 h it calls again);
  - `test_off_mode_makes_no_calls` (a transport that raises if it is called);
  - `test_only_the_identifier_is_sent` (assert the request body or path holds the key and nothing else);
  - `test_retry_once_then_unknown`.
  Add `@pytest.mark.live test_live_smoke`, which checks the VIES test service gives confirmed for `DE`/`100` and IFSC `HDFC0CAGSBK` gives confirmed. It is skipped unless `VO_LIVE_TESTS=1`.
- [ ] Step 2: FAIL.
- [ ] Step 3: implement. Use one module-level `threading.BoundedSemaphore(4)`. Give each service `fetch(key, client) -> Verdict`. Use `httpx.Client(timeout=5)` per lookup, closed after use. `fake.py` returns fixed verdicts: keys starting `"NF"` or ending `"000"` give not_found; keys containing `"DOWN"` give unknown; anything else gives confirmed, with name = the key's mapped name or None.
- [ ] Step 4: the tests pass, and the full suite passes on SQLite and Postgres.
- [ ] Step 5: with `VO_LIVE_TESTS=1 VO_VERIFIERS=live`, run `pytest -m live -q` once and record the output in the report. If it is blocked or fails, write the reason down; do not fake it.
- [ ] Step 6: commit `feat(verify): free real-data checks (VIES, Companies House, GLEIF, IFSC)`.

### Task 3: External checks in the pipeline and the form

**Files:**
- Modify:
  - `backend/app/schema.py` (`Company.lei: str | None = None`, max 20);
  - `backend/app/checks.py` (`check_external`);
  - `backend/app/pipeline.py` (fetch verdicts before the risk stage);
  - `backend/app/confirm.py`, only if a new extracted field is used (none is expected);
  - `backend/app/main.py` (`GET /api/verifiers`, role admin);
  - `frontend/src/components/VendorFields.jsx` (company number for GB "Company number (Companies House)", and an optional LEI for all countries);
  - `frontend/src/pages/Models.jsx` (a verifier status table);
  - `backend/tests/test_permissions.py`.
- Test: `backend/tests/test_external_checks.py`, plus additions in `test_scenarios.py`.

**Interfaces:**
- Consumes: `verify.lookup`, `verify.mode`, `Verdict`.
- Produces:
  - `pipeline.fetch_verdicts(sub: dict) -> list[Verdict]`. It looks up the DE tax_id via vies, the GB `company.registration_number` via companies_house, `company.lei` via gleif when present, and the IN `bank.ifsc` via ifsc. A key is looked up only if it passes the existing format validator.
  - `checks.check_external(ctx, verdicts: list[Verdict]) -> list[dict]`, with stage `"risk"` and check ids `external:<service>`.
  - `Ctx` is unchanged. The verdicts are passed in.

- [ ] Step 1, write the failing tests:
  - confirmed with the same name gives passed;
  - confirmed with a different name gives review, with the exact reason format;
  - status "dissolved" or "LAPSED" gives review;
  - not_found gives review;
  - unknown gives review, with the "We couldn't reach" text;
  - mode off gives `[]`;
  - no row is ever `severity` blocker or fixable;
  - `test_service_down_mid_run_goes_to_review` (fake mode, a key containing DOWN): the run finishes with status pending/internal_review, not error and not rejected;
  - in every `test_scenarios.py` case, the decisions are unchanged with `VO_VERIFIERS=off`;
  - `GET /api/verifiers` gives 403 for a reviewer and 200 for an admin.
- [ ] Step 2: FAIL.
- [ ] Step 3: implement. `fetch_verdicts` runs inside the risk stage, before `check_risk`, so the stage timing shows the wait. The rows go into `all_checks`. The vendor-facing message code is not touched (review rows are internal).
- [ ] Step 4: pytest passes on both stores. `python -m scripts.compare_read_modes` gives 9/9. Then `npm run build` and the e2e (`VO_VERIFIERS=fake`) pass.
- [ ] Step 5: commit `feat: real-data checks in the pipeline; company number and LEI fields`.

### Task 4: Drafts on the server

**Files:**
- Create: `backend/app/drafts.py`
- Modify:
  - `backend/app/db.py` (table `drafts(user_id INTEGER PRIMARY KEY, data TEXT NOT NULL, updated_at TEXT NOT NULL)`);
  - `backend/app/portal.py` (routes);
  - `backend/app/intake.py` (delete the draft in the run's transaction);
  - `frontend/src/pages/portal/PortalNew.jsx`;
  - `frontend/src/api.js`;
  - `frontend/scripts/e2e_auth.mjs`;
  - `backend/tests/test_permissions.py`.
- Test: `backend/tests/test_drafts.py`

**Interfaces:**
- Produces:
  - `GET /api/portal/draft` returns 200 `{"data": {...}, "updated_at": iso}`, or 404 "No draft".
  - `PUT /api/portal/draft` takes the body `{"data": {...}, "base_updated_at": iso | null}` and returns 200 `{"updated_at": iso}`. It returns 409 "This draft was already sent." when the account's last submission is newer than `base_updated_at`, and the draft no longer exists.
  - `DELETE /api/portal/draft` returns 204.
- The UI:
  - autosaves 2 s after the last change and shows "Saved at HH:MM";
  - has a "Save and finish later" button;
  - shows a resume banner with "Continue where you left off" / "Start again";
  - on the Documents step, says "Files aren't saved in drafts. Attach them again before you send."

- [ ] Step 1, failing tests:
  - round trip;
  - 32 KB cap gives 413;
  - another vendor's draft is never visible (each account has its own; GET as vendor B gives 404);
  - older than 30 days gives 404 and the row is deleted;
  - submit deletes the draft;
  - a stale PUT after submit gives 409;
  - staff role gives 403.
  The e2e: type on step 1, wait for "Saved", reload, continue where you left off, and the values are back.
- [ ] Step 2: FAIL.
- [ ] Step 3: implement.
- [ ] Step 4: the tests pass on both stores; the build and the e2e pass; check at 380px.
- [ ] Step 5: commit `feat(portal): save a draft and come back later`.

### Task 5: Bank-detail change requests (backend)

**Files:**
- Create: `backend/app/bank_changes.py`
- Modify:
  - `backend/app/db.py`:
    - table `bank_changes(id TEXT PRIMARY KEY, vendor_id TEXT NOT NULL, owner_user_id INTEGER NOT NULL, bank TEXT NOT NULL, document_key TEXT, checks TEXT NOT NULL, status TEXT NOT NULL, first_by INTEGER, first_at TEXT, called_vendor INTEGER, second_by INTEGER, second_at TEXT, rejected_by INTEGER, note TEXT, created_at TEXT NOT NULL)`;
    - column `vendors.bank TEXT` (the JSON of the bank fields in use).
  - `backend/app/portal.py` and `main.py` (routes);
  - `backend/app/upload_guard.py` (`UPLOAD_PATHS`);
  - `backend/tests/test_permissions.py`.
- Test: `backend/tests/test_bank_changes.py`

**Interfaces:**
- Consumes: `checks._check_bank_formats` and `checks._check_dates` (the bank letter part), via a new `checks.check_bank_change(sub_bank: dict, country: str, letter_fields: dict, verdicts) -> list[dict]`; `verify.lookup("ifsc", …)`; `files.put`; and the extraction cascade for the bank letter (`extract`, as the pipeline uses it).
- Produces:
  - **Vendor routes:**
    - `POST /api/portal/bank-changes` takes multipart (`bank` JSON + `bank_letter` PDF) and returns 201 `{"id", "status_word"}`. It returns 404 if the account has no approved vendor record, 409 "You already have a change in progress." and 429 when over the daily limit.
    - `GET /api/portal/bank-changes` lists your own requests, each with `{id, status_word, created_at}` only.
  - **Staff routes:**
    - `GET /api/bank-changes` (viewer) gives the queue, with masked account numbers (last 4).
    - `POST /api/bank-changes/{id}/approve` (reviewer) takes `{"called_vendor": true, "note": str}`. It returns 409 unless the status is `awaiting_first`, and 422 unless `called_vendor`.
    - `POST /api/bank-changes/{id}/confirm` (reviewer) returns 409 unless the status is `awaiting_second` and the user is not `first_by`. It applies the change.
    - `POST /api/bank-changes/{id}/reject` (reviewer) takes `{"note": str}`.
  - **Writes:** every transition is a conditional `UPDATE bank_changes ... WHERE id=? AND status=?` inside `db.transaction()`, with an audit line. 0 rows updated gives 409. Applying the change updates `vendors.bank` and `vendors.bank_key` in the same transaction.
  - **Emails:** the outbox gets one email to the vendor's original contact email, saying that a change was requested, and one when it is applied.

- [ ] Step 1, failing tests:
  - the happy path: approve, then confirm by another user, gives applied, and the vendor's bank_key changes;
  - the same user confirming gives 409, and the bank is unchanged;
  - two concurrent confirms: exactly one applies (use two threads, or call the conditional update twice);
  - approve without `called_vendor` gives 422;
  - a bad IBAN checksum gives `needs_vendor`;
  - IFSC not_found (fake) gives `awaiting_first`, with a review row in `checks`;
  - another vendor gets 404 on GET or POST of a change that is not theirs;
  - a vendor without an approved record gets 404;
  - 1 open request max, and 3 per day;
  - the reject text to the vendor contains no reason;
  - the old bank details stay in use until applied;
  - audit lines are added, never updated.
- [ ] Step 2: FAIL.
- [ ] Step 3: implement.
- [ ] Step 4: pytest passes on both stores.
- [ ] Step 5: commit `feat: bank-detail changes need two people`.

### Task 6: Bank-detail change screens

**Files:**
- Create:
  - `frontend/src/pages/portal/BankChange.jsx` (vendor);
  - `frontend/src/pages/BankChanges.jsx` (staff queue and detail).
- Modify:
  - `frontend/src/App.jsx`, `frontend/src/api.js`;
  - `frontend/src/pages/portal/PortalHome.jsx` (a "Change bank details" link, shown only when an approved vendor record exists);
  - the nav (staff "Bank changes" for viewer and above);
  - `frontend/scripts/e2e_auth.mjs`.

**Interfaces:**
- Consumes the Task 5 routes.
- The vendor form reuses the bank fields from `VendorFields.jsx`, plus a bank letter upload.
- The staff detail page shows the old and new bank (masked to the last 4) and the check rows. Approve is a checkbox, "I called the vendor on the phone number we already hold and they confirmed this change", plus a note. Confirm is disabled, with the line "You approved this; another person must confirm", when the current user is `first_by`.

- [ ] Step 1, extend the e2e:
  1. The demo vendor (approved) requests a change.
  2. The demo reviewer approves.
  3. The same reviewer sees Confirm disabled.
  4. The demo admin confirms.
  5. The vendor sees "Changed".
  6. At 380px there is no horizontal scroll on both pages.
- [ ] Step 2: FAIL. Step 3: implement. Step 4: build and e2e; `contrast.py` passes; screenshots checked by eye.
- [ ] Step 5: commit `feat(ui): bank-detail change request and two-person approval`.

### Task 7: Document expiry reminders

**Files:**
- Create: `backend/app/reminders.py`, `backend/scripts/send_reminders.py`
- Modify:
  - `backend/app/db.py` (table `reminders(vendor_id TEXT, kind TEXT, threshold INTEGER, due_on TEXT, queued_at TEXT, PRIMARY KEY(vendor_id, kind, threshold))`);
  - `backend/app/main.py`:
    - `GET /api/reminders/upcoming` (viewer);
    - `POST /api/reminders/run` (admin);
  - `backend/app/portal.py` (`GET /api/portal/notices`, vendor: their own expiring documents);
  - the frontend dashboard ("Expiring soon"), and `PortalHome.jsx` notices;
  - `backend/tests/test_permissions.py`.
- Test: `backend/tests/test_reminders.py`

**Interfaces:**
- Produces:
  - `reminders.due(today: date) -> list[dict]`, where each item is `{vendor_id, kind, due_on, threshold}`.
  - `reminders.run(today: date) -> int`: the number of emails queued.
  - The source of expiry dates is the approved run's extracted fields: `insurance_certificate.expiry_date` and `bank_letter.letter_date` + 365 days.
  - `run` also deletes `verifications` rows older than 90 days.
- [ ] Step 1, failing tests:
  - thresholds 30, 7 and 0, each queued once;
  - running twice gives no duplicates;
  - a vendor not approved gives none;
  - the vendor notice shows only their own;
  - the email text has the procurement contact and the portal link;
  - verifications older than 90 days are deleted;
  - `VO_TODAY` (the existing date override in `checks.today`) drives `today`.
- [ ] Step 2: FAIL. Step 3: implement. Step 4: pytest on both stores; build and e2e (the vendor sees the notice when `VO_TODAY` is near the expiry).
- [ ] Step 5: commit `feat: reminders before documents expire`.

### Task 8: Docs and full verification

**Files:**
- Create: `docs/adr/0007-real-data-checks-and-bank-changes.md`
- Modify:
  - `README.md` (plain words: the four checks and what "couldn't check" means; drafts; two-person bank changes; reminders plus a daily cron line; the Companies House key goes in the environment's network secret, never in the code);
  - `CLAUDE.md` (verifiers only return facts; rows never block; tests never call real services);
  - `docs/demo_script.md`;
  - `docker-compose.yml` (`VO_VERIFIERS: ${VO_VERIFIERS:-live}`);
  - `docs/adr/README.md`.
- [ ] Step 1: write the docs.
- [ ] Step 2, verify:
  - pytest on both stores;
  - `compare_read_modes` 9/9;
  - `VO_LIVE_TESTS=1 pytest -m live` (record the result honestly);
  - the build and the e2e;
  - the screenshots, checked by eye;
  - `docker compose config -q` (Docker up: record "not run" if there is no daemon).
- [ ] Step 3: commit `docs: real-data checks, drafts, bank changes, reminders`.
