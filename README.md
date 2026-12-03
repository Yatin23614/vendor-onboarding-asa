# Vendor onboarding: from submission to approval

Case study PS-2 (Operations) for the AI Solutions Analyst role.

A vendor sends a form and their documents. The process reads the documents, checks that everything is complete, consistent and credible, and ends with one clear status: **approved**, **pending** or **rejected**, with every reason visible. If something is missing or wrong, it emails the vendor exactly what to send. When the vendor sends corrections, it runs again. Every step is recorded in an audit trail.

All companies, people, tax IDs and bank accounts are invented.

## Countries

A vendor first chooses the country its company is registered in: **India, the United States, the United Kingdom or Germany** (ADR-0011). The rest of the form follows that choice. One table, `backend/app/countries.py`, says what each country asks for; the form reads a copy of it (`frontend/src/countries.json`).

| | India | United States | United Kingdom | Germany |
|---|---|---|---|---|
| Tax ID | GSTIN and PAN | EIN | UK VAT number | German VAT ID (USt-IdNr.) |
| Bank | Account number (9 to 18 digits) and IFSC; the bank name is filled from the IFSC | Account number and ABA routing number | Account number and sort code, or an IBAN | IBAN (BIC optional) |
| Extra company field | | | Company number (Companies House), optional | |
| Tax document | GST registration certificate | Form W-9 or IRS EIN letter | VAT registration certificate | VAT ID confirmation letter |
| Company document (company or LLP) | Certificate of incorporation | Articles of incorporation or organization | Certificate of incorporation | Commercial register extract (also for a partnership) |
| Bank document | Bank letter or cancelled cheque | Bank letter or voided check | Bank letter | Bank confirmation letter (Bankbestätigung) |
| Insurance document (logistics, facilities, or $250,000 a year or more) | Liability insurance certificate | Certificate of insurance (COI) | Public liability insurance certificate | Liability insurance certificate (Betriebshaftpflicht) |
| Outside check | IFSC directory | | Companies House | EU VIES |

Changing the country clears the tax and bank fields and any attached documents, with a short notice. The server is the judge: a field of another country (an IFSC for a German company, say) is refused with a plain message, and so is a document slot the country doesn't use. A run or draft stored with no country is read as Indian.

## Run it with Docker (any system)

You need only Docker (Docker Desktop on Windows and macOS). It builds the interface, installs Python, Tesseract OCR and every model, and starts the app:

```bash
VO_DEMO_USERS=1 VO_COOKIE_SECURE=0 docker compose up --build
```

Open http://localhost:8000. The two settings turn on demo mode (demo accounts and sample vendors) and let the sign-in cookie work over plain http. Set them explicitly, and only on your own machine: `docker-compose.yml` defaults to demo mode **off** and secure cookies **on**, the safe choice for a real site. Data is kept in a Docker volume, so it survives restarts.

**Start the demo from a fresh database and data folder** after the country change (ADR-0011). The seeded vendor master is written only into an empty database, so an older volume misses the new seed rows (such as V-1031, the US vendor whose account the Apex Office Supplies scenario reuses) and that scenario is then approved instead of rejected. With Docker, `docker compose down -v` removes the old volumes; without Docker, delete the database and the uploads, registry and ela folders in `backend/var/` (keep `backend/var/evals`), or start with a new `VO_VAR_DIR`. Stored rows are never rewritten. Newly recorded LLM readings do reach an existing volume: the container adds them on every start.

Optional LLM: create a file named `.env` next to `docker-compose.yml` containing `GEMINI_API_KEY=your-key`. Without a key, documents are still read locally (text and OCR), and anything that can't be confirmed goes to a reviewer. The image ships with the recorded LLM readings of the sample documents, so even with a free-tier key the demo makes almost no LLM calls.

The production-shaped setup (Postgres for the records, an S3-compatible store for the files) is one flag away, on http://localhost:8001:

```bash
VO_DEMO_USERS=1 VO_COOKIE_SECURE=0 docker compose --profile full up --build
```

Without Compose:

```bash
docker build -t vendor-onboarding .
```

```bash
docker run -p 8000:8000 -v vo-data:/data -e VO_DEMO_USERS=1 -e VO_COOKIE_SECURE=0 vendor-onboarding
```

The two `-e` settings turn on the demo accounts over plain http, as in the Compose command above. Without them the app starts with no users: create the first admin as shown under "A real site" below.

## Signing in

**Forgot password.** Choose **Forgot password?** on the sign-in page. Active, non-demo accounts can request a single-use link valid for 30 minutes. Choosing a new password signs out all existing sessions and clears the temporary-password requirement. Requests always give the same public response for unknown, disabled and eligible addresses. Requests are limited per network address and email; reset attempts are limited separately. Demo accounts cannot be recovered this way.

For local HTTP development (`VO_PUBLIC_URL` uses `localhost` or a loopback IP, `VO_COOKIE_SECURE=0`), recovery messages are saved privately in `/data/password-reset-mail` inside Docker when no SMTP host is configured. After requesting a link, read your message with `docker compose exec app python -m scripts.read_reset_mail your@email.example`. Use `app-full` for port 8001. These files contain short-lived reset links and are never served by the website. Old local messages are removed on subsequent local delivery, not by a continuous timer.

For a public deployment, configure these environment variables in the untracked `.env` file and recreate the app container:

```dotenv
VO_PUBLIC_URL=https://your-public-hostname.example
VO_PASSWORD_RESET_DELIVERY=smtp
VO_SMTP_HOST=smtp.your-provider.example
VO_SMTP_PORT=587
VO_SMTP_SECURITY=starttls
VO_SMTP_FROM=no-reply@your-verified-sender.example
VO_SMTP_USER=your-smtp-user
VO_SMTP_PASSWORD=your-smtp-password
```

The provider must allow the configured sender. `VO_SMTP_SECURITY=ssl` normally uses port 465 (set `VO_SMTP_PORT=465` too); `plain` is accepted only for a local SMTP server. `auto` (the default) uses SMTP when configured and otherwise saves files only for local HTTP development. `file` explicitly selects private server-side message files for development. A public deployment without SMTP does not issue usable reset links; configure delivery before relying on recovery. Links use the configured public URL, never the incoming Host header. Tokens appear in the URL fragment and are removed from the address bar once the page loads; only their hashes are stored in the database. SMTP credentials and tokens are not logged.

Existing limited-role Postgres deployments must run the schema migration as owner and reapply `deploy/postgres-roles.sql` for the two recovery tables.

Successful sign-in always opens the role's dashboard: staff go to `/`, vendors to `/portal`. Previous pages and `next` links do not change that destination. Required password changes still take priority through the existing account guard.

Procurement staff sign in with one of three roles, and each role can do everything the one before it can. Vendors are a fourth, separate kind of account (see "Vendors and Pip" below):

- **Viewer:** reads everything (dashboard, runs, documents, models). Changes nothing. Bank account numbers show only their last 4 digits, and bank letters and the editing (ELA) map are for reviewers: the map is a crop of the scan, which on a bank letter is the account number, so it is reviewer-only for every document.
- **Reviewer:** also submits vendors, sends corrections, and approves or rejects runs waiting on review. Approving needs a second person when the reviewer sent the run themselves (the staff form) or changed its bank or contact details in a correction: they can still reject it, and someone else approves. Built-in sample runs are exempt, so the demo works with one reviewer.
- **Admin:** also adds and manages users and verifies the audit trail.
- **Vendor:** signs up on their own and sees only their own submissions.

**Try it locally.** `VO_DEMO_USERS=1 VO_COOKIE_SECURE=0 docker compose up` turns on demo mode, with three demo accounts: `admin@example.test`, `reviewer@example.test` and `viewer@example.test`, each with the password `demo-password-<role>` (for example `demo-password-reviewer`). The sign-in page shows them as buttons. Without Docker, start the server with `VO_DEMO_USERS=1 VO_COOKIE_SECURE=0` (see "Run it without Docker"). The demo accounts sign in only while demo mode is on: turn it off and they are refused, even if they are still in the database. Never use demo mode outside your own machine: the app logs a loud warning at start-up whenever it is on. Without those two settings, `docker compose up` starts with demo mode off and secure cookies on.

**A real site.** Serve the app over HTTPS with demo mode off. That is what `docker-compose.yml` does by default (`VO_DEMO_USERS=0`, `VO_COOKIE_SECURE=1`); just don't set either one in `.env` (outside Docker, leave both unset). **`VO_DEMO_USERS` must be off on a real site**: the demo accounts and their passwords are public and shared, and demo mode also switches the outside checks to made-up answers. A live site must also run `python -m scripts.send_reminders` once a day (see "Expiry reminders and daily clean-up"). Then create the first admin from the command line. It asks for the password:

```bash
docker compose exec app python -m scripts.create_user you@example.test "Your Name" admin
```

Use `app-full` in place of `app` with the `full` profile. Outside Docker: `cd backend && ../.venv/bin/python -m scripts.create_user you@example.test "Your Name" admin`.

That admin then adds everyone else on the Users page. Passwords need at least 12 characters. The audit trail records the account that acted, not a typed name. The reasons are in ADR-0005 (`docs/adr/`).

- **Temporary passwords.** A password an admin chooses (for a new person, or with "Set temporary password") works only once: after signing in, the person is taken to their account page and must choose their own password before anything else opens.
- **Lockout.** Five wrong tries on one email within 15 minutes lock that email for 15 minutes, from every address: even the right password is refused until the lock ends. Separately, 20 failed sign-ins from one address within 10 minutes (on any emails) block that address for 10 minutes. That slows anyone trying one password against many accounts, and locking many accounts out needs many addresses. To let someone in sooner, an admin clicks **Unlock** next to them on the Users page (`POST /api/users/{id}/unlock`), or sets a temporary password for them (a new password lifts the lock), or, from the command line, `docker compose exec app python -m scripts.unlock <email>` (outside Docker: `cd backend && ../.venv/bin/python -m scripts.unlock <email>`). The sign-in history is kept, and the unlock is in the audit trail. Unlock also lifts the per-address block for each address that user failed from in the last 10 minutes (so after a burst from a shared office address, unlocking one person lets that whole address sign in again); other addresses stay blocked until their 10 minutes end. The per-address block counts the address from `FORWARDED_ALLOW_IPS` (next bullet): behind a proxy that is not listed there, every visitor shares the proxy's address and 20 wrong passwords from anyone would block everyone. The app logs a warning naming the address when it blocks one.
- **Sessions.** A session ends after 12 hours of no use, or 7 days at most.

**Deploying behind a reverse proxy** (nginx, Caddy, a cloud load balancer):

- **`FORWARDED_ALLOW_IPS`.** The sign-up and sign-in limits count the visitor's IP address. Behind a proxy every request seems to come from the proxy, so all visitors would share one limit. Set `FORWARDED_ALLOW_IPS` to the proxy's own address (for example `10.0.0.5`, or a comma-separated list); the app then takes the visitor's address from the proxy's `X-Forwarded-For` header, and only from that address. The default is `127.0.0.1`. Never set it to `*` while port 8000 can be reached directly: anyone could then send a made-up `X-Forwarded-For` and get a fresh limit with each request.
- **Uploads need a `Content-Length`.** The app refuses a form with no `Content-Length` header (413, "This upload is too large."), so that it never reads an upload of unknown size. The proxy must pass the header on, or buffer each upload before sending it on (nginx does this by default with `proxy_request_buffering on`). Other request bodies (JSON) may be up to 64 KB.
- **`VO_PUBLIC_URL` and `VO_PROCUREMENT_CONTACT`.** The site's own address (default `http://localhost:8000`), used for the correction link in vendor messages, and the procurement team's email address (default `procurement@example.test`), shown to vendors on their status page, in Pip's "ask the procurement team" answers and in a "not approved" message.

## Vendors and Pip

For manual demos, open [`demo-kit/index.html`](demo-kit/index.html) for all 15 existing scenarios, copyable form values, matching PDFs and corrections. [`demo-kit/START HERE.txt`](demo-kit/START%20HERE.txt) lists demo accounts, expected outcomes and a suggested presentation order. Regenerate with `.venv/Scripts/python.exe backend/scripts/export_demo_kit.py`.

After sending company registration or a correction, vendors open **Track your request** (`/portal/track/:id`). It shows Accepted, Rejected, On hold, or In progress, with document and registration progress. Existing `/portal/runs/:id` links still work. Progress uses fixed public labels from completed checks; reasons, evidence and scores stay private. Vendors can only access their own requests.

**Vendors sign up themselves.** On the sign-in page a vendor chooses "Create an account" (name, company name, email, password of at least 12 characters). They then get the vendor portal: a step-by-step form (Company, Tax, Bank, Contact and spend, Documents, Check and send), a list of their submissions, and a status page for each. Their status words are: Received, Being checked, We need something from you, Approved, Not approved. A vendor never sees internal checks, scores or reasons, and another vendor's submission answers "not found". Each vendor can have 3 submissions in progress and 10 a day. Sign-up is on by default; set `VO_VENDOR_SIGNUP=0` to close it. It is limited to 5 new accounts and 30 tries per IP address per hour, so typos alone don't block a shared office network; the refusal says roughly when to try again. A duplicate email gets "An account with this email already exists. Sign in instead.", which tells a stranger that the email is registered. I accepted that on purpose (ADR-0006). In demo mode there is a demo vendor: `vendor@example.test` / `demo-password-vendor`.

**Pip is a small helper beside the form.** It reacts to each step, warns about likely problems before the vendor sends, and answers questions. Its face turns sad only after **Next** finds an incorrect value, a missing required field or a refused file. Correcting the attempted step or navigating to another step clears that expression; live hints, unfinished optional fields and chat replies do not make Pip sad. Pip only advises. It never approves or rejects, and it never says why a fraud or sanctions check failed. The rules still decide after sending. Pip stores only one thing in the browser: whether it is minimised.

**How Pip works, in plain words.**

- **Question router (a small neural network, live).** It reads a question, in English, Hindi in Latin letters, or a mix, and guesses which help page it is about. Off-topic chat, other companies, "why did my check fail" and tricks are filed under "other" and refused. On 90 questions kept apart from training it is right 85.6% of the time (macro-F1 0.852), just above its bar of 85%. Since ADR-0011 its data has questions about each country's tax IDs and bank codes again.
- **Problem spotter (a small neural network, shadow).** It guesses from one step of the form whether that step will need a correction. It did not clear its bar on forms from sample vendors it had never seen (its worst step scored AUC 0.403, below a simple baseline), so it is **not used**. Pip warns from simple form rules only. I kept its card, with the bad score, on the Models page instead of lowering the bar.
- **Help search (RAG).** Pip answers only from the app's own help pages (`backend/help/*.md`), split at each `## ` heading. A search method called BM25 finds the best three passages. If none is good enough, Pip says "I don't know that one yet. Ask the procurement team." and the LLM is never called. Otherwise the LLM (Gemini) rewrites the passages as a short answer in plain text, at most 80 words, and the answer names its source. A check before the call refuses off-topic questions, and a check after it blocks banned words. Without the LLM, Pip shows the best passage and its source.

Both networks are plain Python with no new package. They are trained on small made-up data, so the scores say little about real vendors' wording. Check Pip's search with `cd backend && ../.venv/bin/python -m scripts.eval_pet retrieval`.

**A quick check of each file as it is attached** (ADR-0008). On the Documents step (and on the correction form), each PDF is checked as soon as it is chosen: "Checking your document...", then a quiet tick ("Looks fine."), or a short list of plain reasons: blurry or too dark, cut off or turned, the kind of document it looks like when it isn't the one chosen ("This looks like a tax registration certificate, but you attached it as the bank letter"), text can't be read, looks out of date, which details we couldn't find ("the account number"), too big, not a PDF. The vendor can **upload a different file** or choose **"This is correct, send it for review"** (or "Send for review anyway"), with an optional note and an Undo. It is only advice: it never blocks Next or Send, never creates a run, and nothing about the file is kept (no file store, no cache, no draft). It uses the local readers only, never the LLM, and never the editing check. Each check runs in its own process with a memory and time limit, and a PDF of more than 20 pages is refused at once. Files with signs that matter only to a fraud reviewer (an edited-looking scan, someone else's tax ID) get the same "Looks fine." as a clean file, so the check can't be used to tune a forgery. When the form is sent, every check runs again on the file itself; a document the vendor asked about adds one review row for staff ("vendor asked for a person to check it", with their note shown apart as the vendor's words), never a blocker. On a correction, the vendor can withdraw a request for a file they keep. Limits: 30 checks an hour and 2 at once per vendor account.

## Outside checks, drafts and bank changes

**Four outside checks (free, official).** After the documents are read, the app can ask public services whether an ID is real: EU VIES (German VAT IDs), Companies House (UK company numbers), the IFSC directory (Indian bank branches) and GLEIF (LEI codes, any country). Each vendor is asked only about the services of its own country. Companies House needs an API key: the network proxy adds it, the code reads none, and tests never call it (`VO_VERIFIERS=fake`). Each answers one of three things: **confirmed**, **not found** or **couldn't check** (the service was slow, down or refused). Only the ID is sent out, never a name, email or account number. The answer is one more row in the checks. It is **passed**, **review** or **skipped**, and it never blocks a vendor and never asks the vendor for anything. A "not found" or "couldn't check" row sends the run to a person; rules and people decide, not the service. Answers are kept for 24 hours, except "couldn't check", which is never kept. The form has one optional field for it: an LEI. **The IFSC fills the bank name** (ADR-0010): once a well-formed IFSC is typed, the form shows the bank and branch, read-only. If the code is not found or can't be checked just now, the vendor may type the bank name. A bank name on the form that names another bank than the IFSC's, or an IFSC that couldn't be checked, is a review row ("Bank name matches the IFSC code"), never a request to the vendor. An account number whose length its bank doesn't use is also a review (`ids.BANK_ACCOUNT_LENGTHS`; empty until each entry has a public source from the bank, RBI or NPCI). Admins see the latest answer of each service in the **Outside checks** table on the Models page.

`VO_VERIFIERS` is `live` (call the real services), `fake` (made-up answers, for demos and tests) or `off`. If you do not set it (or leave it empty), the app chooses: `off` when `VO_LLM=off`, `fake` in demo mode (`VO_DEMO_USERS=1`), and `live` otherwise. A value you set always wins. Docker Compose leaves it empty, so a local demo (`VO_DEMO_USERS=1`) uses `fake`, and a real site (demo mode off, the Compose default) uses `live`. **The built-in samples are never sent to outside services**, in any mode: their IDs are made up, so a real service would not know them. Each outside row of a sample run is skipped with "Sample data — not checked against outside services.", and the nine sample decisions are the same with the checks off, fake or live. Real vendor submissions in `live` mode are checked; a "not found" or "couldn't check" answer sends that run to a person. Tests never call a real service; a separate group does, only if you ask: `cd backend && VO_LIVE_TESTS=1 VO_VERIFIERS=live ../.venv/bin/python -m pytest -m live -q`.

**Drafts.** A vendor's half-filled form is saved on the server 2 seconds after they stop typing, so they can leave and come back. A draft holds form values only (no files, at most 32 KB), nothing is kept in the browser, and it is deleted when they send the form, or after 30 days.

**Changing bank details takes two people.** A vendor asks for a change in the portal and attaches a new bank letter. The usual bank rules check it. Then one reviewer approves it, after ticking that they **called the vendor** on the number already on file. That number is the contact phone on the vendor's approved submission (an optional field on the form), never one from the request; the page shows it next to the tick box with a link to that run, and the approval's audit line records it. If there is no number on file, the page says so. After a change is applied, the approved run's page says "Bank details changed on <date>", with the bank now in use (last 4 only) and a link to the change. A second, different reviewer confirms. Nobody can do both steps, and either may reject. **The old bank account stays in use until the change is applied.** At the final step the app checks again that the account is not now used by another vendor and that the vendor is still active. A vendor can have 1 open request, and each vendor account can send 3 requests a day. Messages go only to the contact already on file, and account numbers show only their last 4 characters.

## Run it without Docker

You need Python 3.12+ and Node 20+.

```bash
python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt
```

```bash
cd frontend && npm install && npm run build && cd ..
```

```bash
cd backend && VO_DEMO_USERS=1 VO_COOKIE_SECURE=0 ../.venv/bin/uvicorn app.main:app --port 8000
```

The two settings turn on the demo accounts over plain http (see "Signing in"). Open http://localhost:8000, sign in with a demo account, choose **New submission**, then **Run** on any prepared vendor.

LLM: by default it uses Google Gemini's free tier. Set `GEMINI_API_KEY` (free from aistudio.google.com), or any OpenAI-compatible API with `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL`. With `VO_LLM=off` the process still runs on its fallback reader.

Before a demo, read every sample document once so live runs come from the cache (free-tier keys allow only a few calls a minute):

```bash
cd backend && ../.venv/bin/python -m scripts.warm_cache
```

Optional extras: Tesseract OCR (`apt-get install tesseract-ocr`) reads scans when the LLM is down, and `pip install -r backend/requirements-ml.txt` adds LightGBM and RapidOCR. Without them the process still runs; scans then go to a reviewer.

The trained models are committed in `backend/models/`. To rebuild the sample data and retrain everything (about a minute):

```bash
cd backend && ../.venv/bin/python -m scripts.make_samples && ../.venv/bin/python -m scripts.train_models
```

To remake only the synthetic test CA and the signed-certificate scenario (15), leaving the other samples as they are, run `python -m scripts.make_samples authenticity`; to retrain only the authenticity score, `python -m scripts.train_models authenticity`.

PDF samples are marked binary in Git so Windows checkouts preserve their signatures and byte offsets. A signature passes only when it covers the entire current file; even later signatures or archival timestamps go to staff review. Editor metadata is read from decoded XMP too. These are flags for a person, not proof of wrongdoing. The classifier remains in shadow on synthetic data, and production must replace the synthetic Test GSTN CA with official issuer roots ([ADR-0013](docs/adr/0013-authenticity-byte-integrity.md)).

Background readers share a lock around native PDFium calls and close their handles inside it. Local content-addressed files use a separate temporary file per writer, so simultaneous submissions can inspect documents and save the same registry snapshot safely.

Tests (run without the LLM so they always give the same answer; the same suite runs on SQLite and on Postgres). The test tools are kept out of the app's own requirements, so the Docker image does not ship them:

```bash
.venv/bin/pip install -r backend/requirements-dev.txt
```

```bash
cd backend && ../.venv/bin/python -m pytest -q
```

### Production storage (optional)

The demo keeps everything in one SQLite file. For a real team, the same code runs on Postgres for the records and any S3-compatible store for the files (ADR-0003). `docker compose --profile full up` runs all of it (above). To run the app outside Docker against those stores:

```bash
pip install -r backend/requirements-prod.txt
```

Then set `VO_DB_URL` (Postgres), `VO_FILES_URL=s3://vo-files` and, for a store other than AWS, `VO_S3_ENDPOINT`.

**Upgrading a Postgres database.** If the app runs as a limited role (`VO_DB_MIGRATE=0`), run `python -m scripts.migrate` as the owner after each upgrade, then run `deploy/postgres-roles.sql` again, so the app's role gets the new tables, columns and sequences (this version adds the tables for drafts, outside-check answers, bank changes and reminders, the sign-up limit tables `signup_attempts` and `signups_made`, and the `login_events_ip` index for the per-address sign-in limit, and lets the app use them; without them sign-up fails with a server error). To run the tests on Postgres:

```bash
cd backend && VO_DB_URL=postgresql://user:password@localhost:5432/vo_test ../.venv/bin/python -m pytest -q
```

## Expiry reminders and daily clean-up

For an approved vendor, the app watches two documents: the liability insurance certificate (its expiry date) and the bank letter (it counts as old 365 days after the letter date). It queues one email 30 days before, 7 days before and on the day. Each renewed document starts a new set. Running the job twice in a day queues nothing twice. The email says which document, the date, and who to contact. A vendor renews a **bank letter** on the bank-change page (still a two-person change). For **insurance**, the email asks them to send the new certificate to the procurement contact. Staff see the list on the dashboard ("Expiring soon"); a vendor sees their own notices on the portal home page.

The same job also deletes drafts untouched for 30 days and outside-check answers older than 90 days. Run it once a day, for example with this cron line (at 06:10 every day):

```
10 6 * * * cd /path/to/vendor-onboarding && docker compose exec -T app python -m scripts.send_reminders
```

Outside Docker: `cd backend && ../.venv/bin/python -m scripts.send_reminders`. An admin can also run it from `POST /api/reminders/run`. `VO_TODAY` sets "today" for tests and demos. Without a daily run, no reminder is ever sent.

**A live site must run this job every day** (the cron line above, or the same command from your scheduler). The app has no scheduler of its own.

## The process

```
 Vendor form + PDFs
        │
 1 Receive submission ─ store files, start the audit trail
 2 Check completeness ─ required fields and documents for the business type and risk
 3 Read documents ───── local readers first (text layer + label reader, or OCR for scans);
                         a reading is used only if check digits and the form back it up.
                         Otherwise the LLM reads it (text, or the image of a scan).
                         Scans are also checked as images: readable? edited after scanning?
 4 Validate formats ─── the country's tax ID and bank codes (GSTIN, PAN, IFSC; EIN,
                         routing number; UK VAT, sort code; German VAT, IBAN) and LEI,
                         with real check digits; another country's tax ID, or a PAN,
                         CIN or Udyam number in the GSTIN box, is named
 5 Cross-check ──────── form vs certificates vs bank letter: names, tax IDs, account numbers,
                         PAN inside the GSTIN, GST state vs address
 6 Registry and risk ── tax registry status and owner, sanctions list, duplicate vendor,
                         bank account already used by another vendor, document dates;
                         risk score (ranks the review queue, never decides)
 7 Decide ───────────── fixed rules (below)
 8 Notify vendor ────── email with exactly what to send; or approval with vendor ID
        │
 approved ─ added to the vendor master
 pending  ─ waiting on the vendor (resubmit) or on a reviewer (approve / reject with a note)
 rejected ─ reasons for procurement; neutral email to the vendor
```

### How the decision is made

Every check returns a result and a severity:

| Severity | Meaning | Leads to |
|---|---|---|
| Hard stop | Fraud signal, inactive tax registration, sanctions match, duplicate vendor | **Rejected** |
| Vendor must fix | Missing or wrong document, wrong format, name mismatch, expired document | **Pending**, waiting on vendor |
| Needs a person | A close-but-not-exact match, an unreadable scan, a foreign bank account | **Pending**, waiting on review |
| Note | Worth knowing, never changes the decision (e.g. free email domain) | Shown only |

Hard stops beat fixes, fixes beat reviews, and only a clean run is approved.

## Design decisions

**The LLM reads; rules decide.** The LLM does the one thing rules are bad at: reading messy documents in any layout, including scans, and noticing when a "bank letter" is really an invoice. It never decides. Every value it returns is tested by deterministic rules, so the same submission always gets the same answer, and every reason can be traced to a rule. (I used the same split in my previous project, Udyam Digital, for KYC.)

**Local readers first, the LLM last.** Most documents are clean PDFs whose values can be proven right without any model: a tax ID's check digit, an account number equal to the form, a clear title. Those are read locally, in milliseconds, and never leave the machine. The LLM is asked only when a local reading can't be backed up, and always before a check would fail because of something a local reader saw, so a misread can never block a vendor. On the 9 India sample scenarios (13 runs), 38 of 40 documents need no LLM call. Whether every scenario gives exactly the same decisions and check rows as asking the LLM first is to be re-measured: the LLM's readings of several sample documents, among them all 18 documents of the UK, German and US scenarios 10 to 14, are not recorded yet (`python -m scripts.compare_read_modes`; ADR-0002 in `docs/adr/`).

**Each kind of data gets the store it needs, and no more.** Records (runs, checks, vendors, emails) live in one database, so a decision, its vendor-master row, its email and its audit line are saved in one transaction: together or not at all. The audit trail can only be added to (the database refuses edits and deletes), and each line carries the hash of the one before, so any tampering shows (`/api/audit/verify`). Every run records which version of the tax registry and sanctions list it was checked against, so an old decision can be re-checked against exactly those lists, or against today's to see what changed (`/api/runs/<id>/recheck`). File bytes go to a file store named by content, and history questions run on a Parquet copy with DuckDB, away from live runs. I chose against a different specialist database for each job (Mongo, Redis, Kafka, Elasticsearch): the decision and its reasons must always agree, and that's easy in one database and hard across six (ADR-0003).

**A quiet failure still shows.** When an LLM call fails, the run carries on with the local readers, so a vendor never notices, and nor would anyone else. So every call is recorded: how long it took, how it ended (rate limited, server error, bad answer) and the tokens it used. The Models page shows whether the LLM reader is healthy, degraded or failing (judged on the latest 20 calls), how fast it is, and what it costs once you set your provider's current price (`VO_LLM_PRICE_IN_PER_MTOK`, `VO_LLM_PRICE_OUT_PER_MTOK`; prices change too often to hard-code). If the LLM fails twice in a row it is paused for a minute and documents go straight to the local readers, so a run never sits through one timeout after another; then a single call checks whether it's back (`VO_LLM_BREAKER_FAILURES`, `VO_LLM_BREAKER_COOLDOWN`, `VO_LLM_TIMEOUT`). Saved answers are keyed by the document, the model and a hash of the prompt, so changing the prompt re-reads documents instead of serving the old prompt's answers.

**It never guesses.** If the LLM is down, text PDFs are read by a label-based fallback reader and scans by local OCR, and the run continues. If nothing can read a scan, it goes to a person instead of being guessed. A name that is close but not exact ("Alpenblick Consulting Ltd" vs "GmbH") goes to a person too, because close names are exactly how fraud looks.

**Same company, different spelling, still passes.** "Brightline Logistics Pvt. Ltd." on the form and "BRIGHTLINE LOGISTICS PRIVATE LIMITED" on the certificate are the same company. Legal suffixes are normalised before comparing, so clean vendors aren't sent to review for nothing.

**The vendor is told what to do, not how we caught them.** For fixable problems the email lists each item in plain words. For fraud and sanctions hits the vendor gets a neutral message; the detailed reason is only for procurement. Telling a bad actor which check caught them helps them pass it next time.

**Ask once.** If two checks need the same fix (the account holder is wrong on both the form and the bank letter), the vendor sees one request.

**A resubmission only replaces what changed.** Documents and fields the vendor doesn't resend carry over from the earlier attempt, and every attempt is linked so the history is visible.

**The vendor master is live.** An approved vendor is added to the same table the duplicate and shared-bank-account checks read, so the second time the same vendor applies, it is caught as a duplicate.

**A connected workspace, inspired by 6Minded.** A near-black canvas, quiet vertical grid, generous Inter Tight typography, cyan/violet/lime display accents and white pill buttons carry through sign-in, the dashboard and vendor pages ([ADR-0014](docs/adr/0014-reference-inspired-interface.md)). The font is self-hosted with its OFL license; the orbit artwork is original CSS, with no third-party runtime requests. Glass stays on controls and solid surfaces hold content (ADR-0004). Status colours still have words, focus rings remain visible, and reduced motion, more contrast and forced colours are supported. Dark is the default; an explicit `data-theme="light"` palette remains available. `frontend/scripts/contrast.py` reads the actual CSS tokens. Zamp.ai supplies the company identity ([ADR-0015](docs/adr/0015-public-policies-and-zamp-brand.md)); role boundaries, checks and workflows are preserved. Vite fingerprints the assets into `dist/assets/`.

## Company identity and policy pages

This project is under **Zamp.ai**. The official company wordmark appears on sign-in, the header and footer, with a company favicon. The footer is available before and after sign-in and links to `/policies`: privacy, terms, cookies, trademarks/copyright, acceptable use, accessibility, security reporting, data requests, third-party notices and contact/legal information. Official Zamp.ai corporate privacy, terms and contact pages are linked alongside portal-specific notices; no company marketing scripts are embedded. See [ADR-0015](docs/adr/0015-public-policies-and-zamp-brand.md).

Public identity details can be set at frontend build time. For local Vite development, put these in `frontend/.env.local`. For Docker, set them in the Compose environment or root `.env`, then rebuild with `docker compose up -d --build`. All `VITE_*` values are public: never put credentials in them.

| Setting | Default / purpose |
|---|---|
| `VITE_POLICY_OPERATOR` | `Zamp.ai`; displayed operator name |
| `VITE_POLICY_CONTACT_EMAIL` | Empty; the official corporate contact page is used unless a valid email is supplied |
| `VITE_POLICY_ADDRESS` | Empty; correspondence address, when confirmed |
| `VITE_POLICY_COUNTRY` | Empty; country, when confirmed |
| `VITE_POLICY_RETENTION_NOTICE` | Empty; an additional confirmed retention statement |

The notices describe the actual session cookie, help preference, document-handling options and limits of automatic deletion. They do not claim a particular jurisdiction, registered trademark, inherited certification or universal legal coverage. Before real-data use, confirm the deployment's legal details, provider/transfer arrangements, retention schedule and applicable local wording with the responsible organization. Frontend notices do not change API permissions or application decisions.

License texts are served at `/assets/legal-v1/` (font and main interface libraries). This is deliberately under the existing asset mount; a random public path would otherwise return the SPA. Version the directory when changing these immutable assets. Check policy structure and safe configuration with `node frontend/scripts/unit_policies.mjs`; `backend/tests/test_policy_notices.py` checks the vendor guard and cookie accuracy against implementation constants.

## Edge cases

| Scenario | What looks fine | What the process catches | Result |
|---|---|---|---|
| **Konkan Facility Services** | Every document is genuine | The account to be paid belongs to "Rajesh Patil", a person, not the company: the classic invoice-redirection pattern | Pending: asks for a company account. Approved after resubmission |
| **Yamuna Advisory** | The number in the GSTIN box is a valid PAN with the right shape | It's the company's *PAN*, not its GSTIN; the GST certificate shows the real GSTIN | Pending: explains it's the PAN and where to find the GSTIN. Approved after resubmission |
| **Sahyadri Components** | GSTIN valid, check digit right, certificate shows the vendor's own name | The PAN inside the GSTIN isn't the vendor's PAN, and the tax registry says the GSTIN belongs to "Sahyadri Castings". The certificate was edited | Rejected |
| **Vindhya Office Supplies** | All documents consistent | The bank account already belongs to an existing vendor, Summit Stationery (V-1017): a fake-vendor signal | Rejected, vendor not told why |

Two more that the learned image checks handle:

| Scenario | What looks fine | What the process catches | Result |
|---|---|---|---|
| **Coromandel Print & Packaging** | Everything: form, bank letter and registry all agree | The scanned bank letter was edited so its account number matches the fraudster's form. Error-level analysis finds the pasted-in number and outlines it for the reviewer | Pending: a reviewer must confirm with the bank. The vendor isn't told why |
| **Kaveri Fresh Foods** | A cheque was attached | It's a dark, blurry phone photo. The LLM "read" an invented company and an IBAN (a number Indian accounts don't even use) from it; the scan-quality model sets those aside and asks for a clearer copy | Pending: asks for a clear copy. Approved after resubmission |

Also prepared:

- **Lotus Print Works**, a sole proprietor: the "bank proof" is actually an invoice. Paying into the owner's own name is allowed for a sole proprietor, so that passes. Approved after resubmission.
- **Nilgiri Software Solutions**: the bank letter is a tilted, grainy scan with no text. Read from the image by the LLM, or by Tesseract OCR if the LLM is off.
- **Brightline Logistics**: the clean happy path, including the "Pvt. Ltd." vs "PRIVATE LIMITED" spelling and the insurance that logistics vendors must have.

Outside India (ADR-0011):

| Scenario | What looks fine | What the process catches | Result |
|---|---|---|---|
| **Nordwerk Software** (Germany) | A German VAT ID and an IBAN; the bank letter is a tilted, grainy scan with no text | Nothing: the LLM reads the image and the rules check every field it returns (with the LLM off, the scan goes to a reviewer) | Approved |
| **Kestrel Facility Services** (UK) | Every document is genuine | The account to be paid belongs to "Jason Patel", a person, not the company | Pending: asks for a company account. Approved after resubmission |
| **Alpenblick Consulting** (Germany) | A valid VAT number | It is the UK VAT number of its UK sister company, but the GmbH is registered in Germany | Pending: explains the number is from the United Kingdom and asks for the German VAT ID. Approved after resubmission |
| **Apex Office Supplies** (US) | EIN, routing number and documents all consistent | The account already belongs to an existing vendor, Summit Stationery (V-1031) | Rejected, vendor not told why |
| **Copperfield Print & Packaging** (UK) | Form, bank letter and registry agree | The scanned bank letter was edited so its account number matches the form | Pending: a reviewer must confirm with the bank. The vendor isn't told why |

The file itself (ADR-0012):

| Scenario | What looks fine | What the process catches | Result |
|---|---|---|---|
| **Tapti Precision Tools** (India) | Form, registry and every document agree; the GST certificate carries the issuer's genuine digital signature | The file was changed after it was signed, so the signature no longer covers what the page shows | Pending: a reviewer compares it with the issuer's copy. The vendor isn't told why |

Every document is also checked for traces of design or photo editors (Canva, Photoshop, GIMP, online PDF editors), for being saved again on top of the original, and for being the same file another applicant already sent (the same vendor sending its own file again doesn't count). These only ever ask a person to look; they never reject. The signature check trusts a **synthetic test CA** (`backend/app/trust/test_gstn_ca.pem`): a real deployment must set `VO_SIGNATURE_ROOTS` to the official GSTN / issuer roots.

## The learned parts

Ported from my earlier project, Udyam Digital, and retrained on this project's data. One rule for all of them: **a model can flag, rank or ask a person to look; it never approves or rejects a vendor.** Each has a card in `backend/models/` (and on the Models page) saying what it may do, what it learned from and how it scored on data it never saw. A model goes live only if it clears a bar set before training; otherwise it runs in shadow.

| Model | What it does | Scored on unseen data |
|---|---|---|
| **Local reading first** (rules: check digits, form, title, scan quality) | Decides whether a local reading can be used or the LLM must read the document | 38 of 40 documents read without the LLM; same decisions as LLM-first to be re-measured (several sample documents, including those of scenarios 10 to 14, have no recorded LLM reading yet) |
| **Scan quality** (logistic regression on sharpness, brightness, contrast, ink, tilt, glare) | Chance a scan is unreadable. If it is, anything read from the image is set aside and the vendor is asked for a clearer copy | 100% right on held-out documents (synthetic spoilage, so an easy test) |
| **Signs of editing** (error-level analysis) | Outlines a piece pasted into a scan after scanning; sends it to a reviewer | Caught 100% of edits, 6.7% of genuine scans flagged (60 held-out scans) |
| **Local OCR** (Tesseract, or RapidOCR) | Reads scans when the LLM is down | Reads the tilted Nilgiri bank letter scan |
| **Names across scripts** (transliteration + Jaro-Winkler) | "मीरा अय्यर" vs "Meera Iyer": sends possible matches to a reviewer, never passes them alone | F1 0.96 on 89 labelled pairs |
| **Vendor risk score** (logistic regression live, LightGBM in shadow) | Chance a reviewer finds a real problem, from facts known at submission. Orders the review queue with plain reasons | AUC 0.71 on later months; its riskiest tenth has 2.6x the average problem rate |
| **Question router for Pip** (small neural network, live) | Which help page a vendor's question is about, or "other" (refused) | 85.6% right and macro-F1 0.852 on 90 questions kept apart (bar: 85% and 0.80) |
| **Problem spotter for Pip** (small neural network, shadow) | Chance a form step needs a correction. Not used: it missed its bar | Worst step AUC 0.867 (bar 0.85), but it trails a plain logistic regression on the tax step (0.908), so it stays in shadow |
| **Follow-up timing** (90th percentile) | When to chase a vendor (8 days) or a review (2 days) | Learned from 959 replies and 336 reviews |
| **Document authenticity** (logistic regression, shadow) | Chance a file was made or touched by hand, a design editor or an image generator (grain, JPEG settings, fonts, pen strokes, flat patches). Shown to staff only; adds no row while in shadow | AUC 1.0 on synthetic held-out pages, but no real documents yet, and its bar needs 200 labelled real ones, so it stays in shadow |

Plus the pieces that keep models honest: shadow runs (the challenger scores every run, and its agreement with the live model is tracked), drift (for the risk score, PSI between live submissions and the training data; for the scan-quality model, the share of live scans unlike any page it learned from, which would have caught white paper being read as glare on day one, and the share set aside as unreadable; both shown once there are 30) and calibration (Platt scaling, so "26%" means 26%).

Two things testing taught me:

- **The LLM invents values from unreadable images.** From the blurred cheque, Gemini returned a company name and an IBAN that aren't there (Indian accounts don't use IBANs at all). That's why the scan-quality model can veto what was read from an image.
- **A small AUC win isn't a win.** LightGBM once scored 0.72 vs 0.69, but on about 30 problem cases, and it nearly ignored the strongest real signal (then a bank account abroad; the risk model has no country or bank-abroad input today). It now goes live only if it wins in 90% of bootstrap resamples. Today it scores 0.61 vs 0.71 and wins none, so the simpler model is live and LightGBM stays in shadow.

The risk history (3,000 past onboardings) is synthetic, with a known pattern planted in it; a test checks the model finds the strongest one. The forgery check is tested on synthetic edits only, not real forgeries. In Udyam Digital, the page-wide version of this check couldn't separate edited photos from genuine ones; comparing blocks of the same page is what made it work here.

## Assumptions

- Vendors are registered in India, the United States, the United Kingdom or Germany (ADR-0011), each with its own tax ID, bank fields and documents. A record stored with no country is Indian. The vendor risk score has no country input, so it scores foreign vendors on the same signals as Indian ones.
- Insurance is required for logistics and on-site (facilities) vendors, or above $250,000 a year.
- A bank letter must be under 12 months old.
- A company younger than 6 months with more than $100,000 a year of expected spend goes to review.
- The tax registry, sanctions list and vendor master are CSV stand-ins for the real systems (GST portal, OFAC and others, the ERP).
- "Sending" an email means putting it in an outbox table; the content is final, delivery is out of scope.
- Reviewers are trusted users; there is no login in this prototype.

## What I'd build next

- A real GST portal look-up (GLEIF and IFSC are in) and a real sanctions feed.
- An upload page for a renewed insurance certificate (today the vendor emails it).
- Penny-drop bank verification: send a small payment and check the name the bank returns.
- A vendor-facing upload page behind the link in the email.
- Login with roles, so only procurement can approve.
- Reminder emails when a vendor hasn't replied in 3 days.

## Project layout

```
backend/
  app/
    pipeline.py   the stages, events and decision flow
    checks.py     every rule (one row per check, with reason and request)
    decide.py     rules to decision; the vendor email
    extract.py    PDF reading: LLM, vision for scans, OCR and label fallbacks, cache
    scan.py       scans as images: quality model, editing check (ELA), OCR
    risk.py       vendor risk score;  timing.py  follow-up dates
    person_names.py  names across Indian scripts
    ml/           model cards, logistic regression, metrics, shadow runs, drift
    ids.py        tax ID and bank code formats and check digits
    names.py      company-name comparison
    registry.py   tax registry, sanctions list (with snapshots), vendor master
    db.py         system of record: SQLite or Postgres, transactions, hash-chained audit
    files.py      file store: local folder or S3, named and checked by content
    analytics.py  Parquet export and DuckDB history
    confirm.py    when a local reading can be trusted without the LLM
    portal.py     the vendor portal API (own submissions only);  doccheck.py  the live document check (advice only)
    verify/       the two outside checks (GLEIF, IFSC): facts only
    drafts.py     saved drafts;  bank_changes.py  two-person bank changes;  reminders.py  expiry reminders
    pet/          Pip: router, spotter, BM25 help search, answer and guards
    main.py       the API, and serves the built frontend
  help/           the help pages Pip answers from
  data/           synthetic registry, sanctions list, vendor master
  samples/        the demo vendors (form + PDFs)
  models/         trained model cards (JSON) and the LightGBM model
  scripts/        make_samples.py builds the data; train_models.py trains every model;
                  warm_cache.py fills the LLM cache; eval_extract.py tests the reading prompt
  evals/extract/  the reading-prompt test set: printed values of every sample page, damaged copies, baseline score
  tests/
frontend/         React (Vite): dashboard, new submission, live run view
docs/demo_script.md   the 5-minute demo, step by step
docs/adr/             architecture decisions (local-first reading, storage, interface, sign-in, vendor portal and Pip, outside checks and bank changes)
deploy/               Postgres role for the app (audit is insert-only)
Dockerfile            one image: interface, API, Tesseract, models
docker-compose.yml    the app alone (SQLite), or with Postgres + S3 (--profile full)
```


## Deploy on Render

`render.yaml` describes one Docker web service. In Render choose New > Blueprint, pick this repo, and fill in `VO_PUBLIC_URL` (your `https://<name>.onrender.com` address), `VO_PROCUREMENT_CONTACT`, `VO_ADMIN_EMAIL` and `VO_ADMIN_PASSWORD` (12 characters or more). The admin account is made at start-up if it does not exist. The free plan sleeps when idle and loses `/data` on every restart; use the starter plan with the disk in `render.yaml` to keep data.
