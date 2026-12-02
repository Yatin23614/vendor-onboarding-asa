# ADR-0007: Real-data checks, drafts, two-person bank changes and expiry reminders

**Status:** Accepted (built 2026-12-01). Changed by [ADR-0009](0009-india-only.md): EU VIES and Companies House were removed with the other countries; GLEIF and the IFSC directory remain, and no key is needed.
**Date:** 2026-12-01
**Deciders:** Yatin (owner)

## Context

Phase 1 checked a vendor against CSV stand-ins for the real registries. A real site needs more:

- A tax ID can have a correct check digit and still not exist. Free official services can say if it does.
- A vendor who is half-way through a long form should not lose their work.
- Bank details are the money. Changing them after approval is how invoice-redirection fraud works, so one person should never be able to do it alone.
- An insurance certificate or a bank letter goes out of date after approval, and nobody notices.

The core rule stays the same: readers and look-ups report facts, **rules decide** (ADR-0001, ADR-0002). Constraints: no new package, free services only, no secret in the code, and the whole app must still run with one command and with no internet.

## Decision

**1. Four outside checks that only report facts** (`backend/app/verify/`).
- EU VIES (VAT numbers), Companies House (UK company number), GLEIF (LEI) and the IFSC directory (Indian bank branches).
- Each answers `confirmed`, `not_found` or `unknown`. Nothing else.
- The answer becomes a row in the checks. The row is `passed`, `review` or `skipped`. It is **never a blocker** and never a request to the vendor. A wrong or missing answer sends a run to a person, it never rejects one (Ruling BA).
- Only the identifier leaves the server. No name, email or account number is sent.
- Cache for 24 hours. An `unknown` answer is never cached, so a short outage is not remembered.
- Each call has a 5 second timeout and one retry. At most 4 calls run at once, and a call waits at most 2 seconds for a free slot. After that the answer is `unknown`, so a slow service cannot stall a run.
- `VO_VERIFIERS` is `off`, `live` or `fake`. A value that is set wins. Empty or unset means the app chooses: `off` when `VO_LLM=off`, `fake` in demo mode (`VO_DEMO_USERS=1`), `live` otherwise. Docker Compose passes it empty (Ruling BN).
- Runs of the built-in samples (source `sample:…`, and resubmissions that go back to one) never call outside services, in any mode. Their IDs are made up. Each service the form would use gives one skipped row: "Sample data — not checked against outside services." Real vendor submissions in `live` mode are checked (Ruling BN). Tests and CI never call a real service: they use `fake` or `off`. A separate test group (`-m live`) calls the real services, and only when `VO_LIVE_TESTS=1`.
- The form has two new optional fields: the UK company number (UK vendors only) and the LEI. A badly formed one gives a fixable format row, and is not looked up (Ruling BC). Both are capped at 64 characters (Ruling BD).
- Admins see an "Outside checks" table on the Models page: the latest answer for each service, and when.
- The Companies House key is a **network secret**. The network proxy adds it to the request, so the code sends no key and holds none. The service wants HTTP Basic: the key as the user name and an empty password. When the key is in the wrong format, the service answers 400 and the check shows "unknown" and goes to a person. Nothing breaks. If Companies House shows "couldn't check", re-save the key as HTTP Basic (key as user name, empty password) for `api.company-information.service.gov.uk`.

**2. Drafts.** A vendor's half-filled form is saved on the server two seconds after they stop typing.
- Form values only. No files, and nothing is stored in the browser.
- At most 32 KB.
- Deleted when the form is sent (in the same transaction as the run), and after 30 days by the daily job. A draft can hold bank details, so it does not stay for ever.

**3. Bank-detail changes need two different staff members.** (`backend/app/bank_changes.py`)
- A vendor asks for a change from their portal, with a new bank letter. The same rules as onboarding check it. A format or letter problem goes back to the vendor in plain words, never a fraud or sanctions reason (Ruling BF).
- The first reviewer must tick "I called the vendor on the phone number we already hold and they confirmed this change". The second reviewer confirms. The same person can never do both.
- Anyone may reject, including the first approver, because a rejection never moves money (Ruling BJ).
- **The old bank stays in use until the change is applied.** A request that is stuck, rejected or never confirmed changes nothing.
- When the second reviewer confirms, the app re-checks, inside the same transaction, that the account is not now used by another vendor and that the vendor is still active. If not, it refuses with 409 and the request stays waiting (Ruling BH).
- Limits: 1 open request for each vendor record (the database itself enforces this), and 3 requests a day per vendor account.
- Emails go only to the contact already held on the vendor record, never to an address in the request.
- Account numbers are masked to the last 4 characters in the screens, the messages and the check reasons, whatever their length (Ruling BI).
- A new request from the vendor replaces their own request that was waiting for them (Ruling BF).
- Responses that carry bank details are sent with `Cache-Control: no-store` (Ruling BE).

**4. Reminders and a daily clean-up.** (`backend/app/reminders.py`, `python -m scripts.send_reminders`)
- For an approved vendor: the insurance certificate and the bank letter. The insurance expires on its own date. The bank letter is treated as old 365 days after its letter date.
- One email each at 30 days, 7 days and 0 days before. A job that missed days sends only the most urgent one it has now reached.
- The key is vendor, document, threshold **and due date** (Ruling BL). A renewed document has a new date, so the next cycle sends reminders again. Two runs on the same day queue each email once.
- The bank letter is renewed through the bank-change page, which is still a two-person change (Ruling BK). There is no insurance upload in this phase: the email asks the vendor to send the new certificate to the procurement contact. Emails never point to the new-vendor form, which would be rejected as a duplicate.
- The same daily job deletes drafts older than 30 days and stored outside-check answers older than 90 days.
- The new tables are `drafts`, `verifications`, `bank_changes` and `reminders`. `deploy/postgres-roles.sql` grants the app's role what it needs on each. The app never updates or deletes `reminders` rows.

**5. Hardening that came with it.** The form-size limit now applies only on upload routes. Every other route takes 64 KB at most. Files that one request is storing are counted while "in flight", so a failing request cannot delete a file that another request has just saved.

## Options considered

### Option A: Let the outside answer reject a vendor
**Cons:** a public service being down, or slow, or wrong, would reject real vendors. **Rejected.** Facts become review rows, and a person decides.

### Option B: Paid look-up services
**Pros:** more complete. **Cons:** cost, contracts and a key for each. **Not chosen.** The four free services cover the four countries in the case.

### Option C: One person approves a bank change
**Cons:** the exact weakness invoice fraud uses. **Rejected.**

### Option D: Save the draft in the browser
**Cons:** bank details would sit on the vendor's computer, and the draft would not follow them to another device. **Not chosen.**

### Option E: A scheduler inside the app for reminders
**Cons:** a second process to run and to keep from sending twice. **Not chosen.** One command, run once a day by cron, is simple and safe to run twice. An admin can also trigger it.

## Consequences

- With a service unreachable, a real submission's outside row says "couldn't check" and that run goes to a person, so in `live` mode an outage **does** change real decisions (approved becomes pending, never rejected). The app still works. The nine sample scenarios give the same decisions with the checks off, fake or live, because samples are never sent out (tested with every service answering 404).
- A real site must run `python -m scripts.send_reminders` daily and must keep `VO_DEMO_USERS` off: demo accounts are shared, and demo mode switches the outside checks to made-up answers.
- A deployment needs a daily cron line, or reminders are never sent.
- Insurance renewal is manual by email for now.
- The in-flight file counter is per process, so run one app process (one uvicorn worker).
- Companies House stays at "unknown" until its key is saved in the right format.
- First approval of a bank change needs a number to call (BO). If the approved run has no phone (or one that fails `phone_ok`: 7 to 15 digits in a phone layout), the approval is refused (409) unless the staff member enters the number they called and where it came from (10 to 200 characters). Both go into the `bank_change_approved` audit line; with a number on file the line says `number_source: "on_file"`.
- Sample shortcuts exist only in demo mode (BR). With `VO_DEMO_USERS` not 1, `POST /api/runs/sample/{name}`, `resubmit-sample` and a staff resubmit of a run that goes back to a sample give 404, because sample runs skip the outside checks and would approve a vendor without them. `GET /api/samples` is 404 too, the interface hides the sample buttons, and approving a run that goes back to a sample is refused (409); rejecting it still works. `readmodes.py` is reached by scripts and tests only, never by a route, so it needs no guard. An unknown `VO_VERIFIERS` value logs a warning at start-up.
- `/api/vendors` no longer returns `bank_key` (it holds the full account number or IBAN); the key stays in the database for matching (BP).
- The first bank account is guarded too (security review H1). When a staff member's correction changes a run's bank or contact details, the run goes to review (row `staff_changed_bank_or_contact`), and that staff member can't approve it or any later run in the chain (409); another reviewer must. The audit line of each correction records `changed` (bank, contact). The vendor's own corrections and the canned sample corrections are not staff changes.
- Viewers see account numbers and IBANs masked to the last 4 on run pages and the live stream, and can't open bank letters; reviewers and admins see them in full.
