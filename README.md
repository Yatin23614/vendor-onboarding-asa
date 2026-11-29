# Vendor onboarding: from submission to approval

Case study PS-2 (Operations) for the AI Solutions Analyst role.

A vendor sends a form and their documents. The process reads the documents, checks that everything is complete, consistent and credible, and ends with one clear status: **approved**, **pending** or **rejected**, with every reason visible. If something is missing or wrong, it emails the vendor exactly what to send. When the vendor sends corrections, it runs again. Every step is recorded in an audit trail.

All companies, people, tax IDs and bank accounts are invented.

## Run it

You need Python 3.12+ and Node 20+.

```bash
python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt
```

```bash
cd frontend && npm install && npm run build && cd ..
```

```bash
cd backend && ../.venv/bin/uvicorn app.main:app --port 8000
```

Open http://localhost:8000. Choose **New submission**, then **Run** on any prepared vendor.

LLM: by default it uses Google Gemini's free tier. Set `GEMINI_API_KEY` (free from aistudio.google.com), or any OpenAI-compatible API with `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL`. With `VO_LLM=off` the process still runs on its fallback reader.

Before a demo, read every sample document once so live runs come from the cache (free-tier keys allow only a few calls a minute):

```bash
cd backend && ../.venv/bin/python -m scripts.warm_cache
```

Tests (78, run without the LLM so they always give the same answer):

```bash
cd backend && ../.venv/bin/python -m pytest -q
```

## The process

```
 Vendor form + PDFs
        │
 1 Receive submission ─ store files, start the audit trail
 2 Check completeness ─ required fields and documents for this country, business type and risk
 3 Read documents ───── LLM reads each PDF (text, or the image of a scan) into fields,
                         and says what the document really is
 4 Validate formats ─── tax ID and bank codes, with real check digits (GSTIN, PAN, EIN,
                         UK VAT, German VAT, IBAN, IFSC, ABA routing, sort code)
 5 Cross-check ──────── form vs certificates vs bank letter: names, tax IDs, account numbers,
                         PAN inside the GSTIN, GST state vs address, bank country
 6 Registry and risk ── tax registry status and owner, sanctions list, duplicate vendor,
                         bank account already used by another vendor, document dates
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

**It never guesses.** If the LLM is down, text PDFs are read by a label-based fallback reader and the run continues. A scan can't be read that way, so it goes to a person instead of being guessed. A name that is close but not exact ("Alpenblick Consulting Ltd" vs "GmbH") goes to a person too, because close names are exactly how fraud looks.

**Same company, different spelling, still passes.** "Brightline Logistics Pvt. Ltd." on the form and "BRIGHTLINE LOGISTICS PRIVATE LIMITED" on the certificate are the same company. Legal suffixes are normalised before comparing, so clean vendors aren't sent to review for nothing.

**The vendor is told what to do, not how we caught them.** For fixable problems the email lists each item in plain words. For fraud and sanctions hits the vendor gets a neutral message; the detailed reason is only for procurement. Telling a bad actor which check caught them helps them pass it next time.

**Ask once.** If two checks need the same fix (the account holder is wrong on both the form and the bank letter), the vendor sees one request.

**A resubmission only replaces what changed.** Documents and fields the vendor doesn't resend carry over from the earlier attempt, and every attempt is linked so the history is visible.

**The vendor master is live.** An approved vendor is added to the same table the duplicate and shared-bank-account checks read, so the second time the same vendor applies, it is caught as a duplicate.

## Edge cases

| Scenario | What looks fine | What the process catches | Result |
|---|---|---|---|
| **Kestrel Facility Services** (UK) | Every document is genuine | The account to be paid belongs to "Jason Patel", a person, not the company: the classic invoice-redirection pattern | Pending: asks for a company account. Approved after resubmission |
| **Alpenblick Consulting** (Germany) | The tax ID is a valid VAT number with a correct check digit | It's a *UK* VAT number (of a UK sister company) and the certificate says "Ltd", not "GmbH" | Pending: explains it's a UK number and asks for the German one. Approved after resubmission |
| **Sahyadri Components** (India) | GSTIN valid, check digit right, certificate shows the vendor's own name | The PAN inside the GSTIN isn't the vendor's PAN, and the tax registry says the GSTIN belongs to "Sahyadri Castings". The certificate was edited | Rejected |
| **Apex Office Supplies** (US) | All documents consistent | The bank account already belongs to an existing vendor, Summit Stationery (V-1017): a fake-vendor signal | Rejected, vendor not told why |

Also prepared:

- **Lotus Print Works**, a sole proprietor: the "bank proof" is actually an invoice. Paying into the owner's own name is allowed for a sole proprietor, so that passes. Approved after resubmission.
- **Nordwerk Software**: the bank letter is a tilted, grainy scan with no text. Read from the image by the LLM; goes to a reviewer if the LLM is off.
- **Brightline Logistics**: the clean happy path, including the "Pvt. Ltd." vs "PRIVATE LIMITED" spelling and the insurance that logistics vendors must have.

## Assumptions

- Vendors register in one of four countries: India, United States, United Kingdom, Germany. Each has its own tax ID and bank code rules.
- Insurance is required for logistics and on-site (facilities) vendors, or above $250,000 a year.
- A bank letter must be under 12 months old.
- A company younger than 6 months with more than $100,000 a year of expected spend goes to review.
- The tax registry, sanctions list and vendor master are CSV stand-ins for the real systems (GST portal, VIES, OFAC and others, the ERP).
- "Sending" an email means putting it in an outbox table; the content is final, delivery is out of scope.
- Reviewers are trusted users; there is no login in this prototype.

## What I'd build next

- Real registry lookups (GST, VIES, IRS TIN matching) and a real sanctions feed.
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
    extract.py    PDF reading: LLM, vision for scans, fallback reader, cache
    ids.py        tax ID and bank code formats and check digits
    names.py      company-name comparison
    registry.py   tax registry, sanctions list, vendor master
    main.py       the API, and serves the built frontend
  data/           synthetic registry, sanctions list, vendor master
  samples/        the demo vendors (form + PDFs)
  scripts/        make_samples.py builds the data; warm_cache.py fills the LLM cache
  tests/
frontend/         React (Vite): dashboard, new submission, live run view
docs/demo_script.md   the 5-minute demo, step by step
```
