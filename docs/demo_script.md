# Demo script (5 minutes)

Before recording: reset the database, warm the cache, start the server.

```bash
rm -f backend/var/vendor_onboarding.db*
```

```bash
cd backend && ../.venv/bin/python -m scripts.warm_cache && ../.venv/bin/uvicorn app.main:app --port 8000
```

## 0:00 The problem (20 s)

Show the empty dashboard. "Before a company pays a vendor, someone checks they're real. Today it's manual, the follow-up is manual, and the only audit trail is an inbox. This process takes a vendor's form and documents and ends with approved, pending or rejected, with the reasons, and tells the vendor what's missing."

## 0:20 Happy path: Brightline Logistics (60 s)

New submission, Run on Brightline. While it runs, walk down the stages.

- Read documents: "The LLM reads each PDF into fields and says what the document really is. It doesn't decide anything."
- Validate formats: "Real check digits: a GSTIN typo is caught here."
- Cross-check: "The form says 'Pvt. Ltd.', the certificate says 'PRIVATE LIMITED'. Same company, so it passes. Rules, not the LLM, made that call."
- Verdict: Approved, vendor ID created, welcome email.

## 1:20 Edge case: Kestrel, personal bank account (70 s)

Run Kestrel. "Every document is genuine. But the account belongs to Jason Patel, a person. That's how invoice-redirection fraud works." Open the email: one clear request, even though two checks found it. Click **Send the vendor's corrections**: attempt 2, only the bank letter changed, approved. Point at the attempt history.

## 2:30 Edge case: Sahyadri, borrowed GSTIN (60 s)

Run Sahyadri. "This one looks perfect. Valid GSTIN, right check digit, the certificate has their name." Open Cross-check: the PAN inside the GSTIN is someone else's. Open Registry: the GSTIN belongs to Sahyadri Castings. Rejected. Open the email: "We don't tell them which check caught them."

## 3:30 Edge case: Apex, shared bank account (30 s)

Run Apex. "Brand-new LLC, consistent documents, but its bank account already belongs to an existing vendor. Rejected and escalated."

## 4:00 Dashboard and judgement (45 s)

Back to the dashboard: status mix, history, most common problems. "Things the vendor can fix go back to the vendor; close calls go to a person (show the Approve / Reject panel on an internal-review run); hard stops are rejected. The LLM reads, the rules decide, so every answer is repeatable and explainable. If the LLM is down, text PDFs still go through and scans go to a person."

## Backup runs for the live interview

- Copperfield: everything matches because the bank letter was edited to match. Open Read documents: the pasted account number is outlined. "The models never decide; this one asks a person to call the bank."
- Kaveri: the blurry cheque photo. Open Read documents: the values the LLM invented are struck through. "The LLM made up a company and an IBAN; the scan-quality model refused to trust them."
- Dashboard, Riskiest: the risk score orders the queue; open the Models page to show each model's card, shadow challenger and drift.

- Alpenblick: German company with a UK VAT number (valid format, wrong country). Then send corrections.
- Lotus Print Works: an invoice uploaded as bank proof.
- Nordwerk: a scanned bank letter read from the image.
- Run Brightline a second time: caught as a duplicate of the vendor just approved.
- Fill in the form yourself with fields left blank: it lists what's missing.
