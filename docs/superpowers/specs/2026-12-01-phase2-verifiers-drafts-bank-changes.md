# Phase 2: real-data checks, drafts, bank-detail changes, expiry reminders

Date: 2026-12-01. Status: approved by the standing /goal ("plan and execute automatically").
Builds on: ADR-0002 (readers read, rules decide), ADR-0005 (login and roles), ADR-0006 (vendor portal and Pip).

## Why

The goal for this phase is a product that can go live. Three gaps stand out against vendor portals on the market (Coupa, SAP Ariba, GEP, Eftsure, Odoo and ERPNext portals):

1. **No real checks.** We only check against made-up registries.
2. **Vendors lose their work.** A vendor who closes the tab must start again.
3. **No safe way to change bank details.** After onboarding, the only way is a new submission. Fake "please change our bank account" emails are the largest payment-fraud route after onboarding.

Vendors also need reminders before their documents expire.

## 1. Real-data checks (free, no subscription)

| Check | Service | Key | What it confirms |
|---|---|---|---|
| EU VAT number (we onboard DE) | EU VIES REST `POST https://ec.europa.eu/taxation_customs/vies/rest-api/check-vat-number` | none | the VAT number is valid and active; the registered name when the member state shares it |
| UK company number | Companies House `GET https://api.company-information.service.gov.uk/company/{number}` | free key, sent by the network proxy (HTTP Basic) | the company exists, its status (active / dissolved…), its registered name |
| LEI (optional field) | GLEIF `GET https://api.gleif.org/api/v1/lei-records/{lei}` | none | the LEI exists, its status, its legal name |
| India IFSC | `GET https://ifsc.razorpay.com/{IFSC}` | none | the branch code exists, and which bank and branch it is |

Rules:

- **Three outcomes only.** Every verifier answers `confirmed`, `not_found` or `unknown`.
  - `unknown` covers a timeout, a 5xx, a 429, VIES `MS_UNAVAILABLE` / `MS_MAX_CONCURRENT_REQ`, a missing key, or a 401 or 403.
  - `unknown` NEVER fails a check. It sends the run to a person with the line "We couldn't reach <service> just now".
- **Verifiers never decide (ADR-0002).** A verifier only returns facts. The rules in `checks.py` turn the facts into check rows, and these rows can only be `passed`, `review` or `skipped`, never `blocker`.
  - Why never blocker: outside data can be stale or wrong. A person makes the hard call.
  - `not_found` for a well-formed number is `review`, with the reason "<service> has no record of <id>".
  - A name that differs from the submitted legal name is `review`. A name that matches (`names.compare` returns "same") is `passed`.
  - A non-active status (dissolved, lapsed, inactive) is `review`.
- **Caching.** Results are stored in a `verifications` table keyed by (service, key), with the time they were checked.
  - A `confirmed` or `not_found` result is reused for 24 hours. An `unknown` result is never reused.
  - The table holds only what the service returned about a business identifier. Registry data about a company is not personal data, but we still keep it no longer than 90 days.
- **Settings.** `VO_VERIFIERS`:
  - `off` adds no rows and makes no calls. This is the default when `VO_LLM=off`, as in tests and the CI demo.
  - `live` calls the real services. This is the docker-compose default.
  - `fake` uses fixed answers for tests and the e2e.
  - Each call has a 5 s timeout and at most 1 retry. At most 4 calls run at once per process.
- **Status page.** Staff with role `admin` can see each service's last outcome and when it happened (`GET /api/verifiers`), on the Models page.
- **Privacy.** We send only the business identifier, never a person's name, email or bank account number. The IFSC is a branch code, not an account.
- **Vendor-facing text.** Nothing new. A review row is internal; the vendor sees "Being checked".

## 2. Save a draft and come back later

- **Storage.** One draft per vendor account is kept on the server, in a `drafts` table: user id, JSON form values, and when it was updated. File uploads are NOT kept in drafts; the vendor attaches PDFs again on the Documents step, and the page says so.
- **Routes.** `GET`, `PUT` and `DELETE /api/portal/draft` (vendor only):
  - the body limit is 32 KB, with the same pydantic shape as a submission but every field optional;
  - a draft older than 30 days is deleted when it is read;
  - sending the submission deletes the draft in the same transaction as the run.
- **The form.**
  - It saves 2 s after typing stops and shows "Saved" with the time.
  - A "Save and finish later" button saves and goes to /portal.
  - Opening /portal/new with a draft offers "Continue where you left off" or "Start again".
- **Browser.** Ruling AI stands: nothing is stored in the browser.

## 3. Bank-detail change requests (two people approve)

- Only a vendor whose submission was **approved** can ask for a change of bank details for that vendor record: `POST /api/portal/bank-changes`, with the new bank fields plus a bank letter PDF.
- **Checks on a request.** It runs the bank format checks, the IFSC verifier and the bank letter checks, using the same rules as onboarding. Its status is:
  - `blocked`, if a blocker fires;
  - `needs_vendor`, if a fixable problem fires (the vendor can send it again);
  - `awaiting_first` otherwise.
- **Two-person approval.**
  - **First approver** (role reviewer or admin): approves after ticking "I called the vendor on the phone number we already hold and they confirmed this change". The status becomes `awaiting_second`.
  - **Second approver:** a different reviewer or admin confirms. Then the new details replace the old in the vendor record (`vendors.bank_key` plus the new bank JSON on the vendor), and the status becomes `applied`.
  - **Rejecting:** either person can reject at any time, with a note, and the status becomes `rejected`.
  - The same user can never both approve and confirm one request; anyone may reject.
- **Old details stay in use until `applied`.** Every action writes an audit line, and the writes for each action happen in one transaction.
- **What the vendor sees:** "Received", "Being checked", "We need something from you", "Changed" or "Not changed". A rejection never says why beyond "Contact <procurement contact> if you have questions".
- **Limits:** at most 1 open request per vendor record, and 3 requests per day per vendor account.
- **Emails:** each change queues an email to the contact address we already held, not only the new one. That is a standard fraud control: the real owner hears about the change.

## 4. Document expiry reminders

- These apply to approved vendors only. Two things can expire:
  - the liability insurance (`expiry_date` from the certificate);
  - the bank letter, which goes stale 365 days after its `letter_date`.
- **Reminder job.** `python -m scripts.send_reminders` (also `POST /api/reminders/run`, role admin) queues one outbox email per (vendor, document, threshold), at 30 days and at 7 days before expiry, and once at expiry.
  - It is idempotent through a `reminders` table with a unique (vendor_id, kind, threshold).
  - Run it daily (cron note in the README).
- **Staff:** the dashboard gains an "Expiring soon" list (`GET /api/reminders/upcoming`, role viewer).
- **Vendor:** the portal home shows "Your insurance certificate expires on <date>. Send the new one." It links to a document update flow, which reuses the correction route of the approved run's vendor record. For this phase, the link opens a prefilled new submission marked as a renewal.

## 5. Hardening carried over (Rulings AO, AP)

- **AO:** while one request is still storing a file, another request's cleanup must not delete it. Keep an in-process count of in-flight file keys under a lock.
- **AP:** the form-size limit applies only to the upload routes (`/api/runs`, `/api/portal/runs`, `/api/portal/runs/{id}/resubmit`, `/api/runs/{id}/resubmit`, `/api/portal/bank-changes`). Every other route uses the 64 KB JSON limit, whatever its Content-Type.

## Out of scope

- HMRC VAT, because it needs OAuth registration and its terms are not confirmed.
- GST public search, because it is behind a captcha.
- Paid sanctions data.
- Bank account ownership checks, because they need paid providers.
- Sending real email (the outbox stays as it is).
- Two-factor login (a later phase).
