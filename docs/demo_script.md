# Demo script (5 minutes)

Before recording: reset the database and the data folder, warm the cache, start the server. After the country change (ADR-0011) an old database misses the new vendor master rows, and the Apex Office Supplies (US) scenario is then approved instead of rejected, so always start fresh (with Docker: `docker compose down -v`). Most documents are now read locally, but warming the cache means the few that go to the LLM are answered at once.

```bash
rm -rf backend/var/vendor_onboarding.db* backend/var/uploads backend/var/registry backend/var/ela
```

(This keeps `backend/var/evals`, the saved eval baselines.)

```bash
cd backend && ../.venv/bin/python -m scripts.warm_cache && VO_DEMO_USERS=1 VO_COOKIE_SECURE=0 ../.venv/bin/uvicorn app.main:app --port 8000
```

## Before 0:00: sign in

The site is staff-only. Open http://localhost:8000 and sign in as the reviewer: click **Reviewer** on the sign-in page (the start command above turns on the demo accounts with `VO_DEMO_USERS=1 VO_COOKIE_SECURE=0`; with Docker, `VO_DEMO_USERS=1 VO_COOKIE_SECURE=0 docker compose up` does the same), then **Sign in**. Later, when you approve or reject a run, say that the audit trail records `reviewer@example.test`, not a typed name. The dashboard also shows what is waiting for you.

## 0:00 The problem (20 s)

Show the empty dashboard. "Before a company pays a vendor, someone checks they're real. Today it's manual, the follow-up is manual, and the only audit trail is an inbox. This process takes a vendor's form and documents and ends with approved, pending or rejected, with the reasons, and tells the vendor what's missing."

## 0:20 Happy path: Brightline Logistics (60 s)

New submission, Run on Brightline. While it runs, walk down the stages.

- Read documents: open it. Every card says **No LLM needed** and what backed the reading up. "These are read locally, in milliseconds, and never leave our machine. A reading is only used if check digits and the vendor's own form agree with it. Otherwise the LLM reads it. Either way, readers only read; they never decide."
- Validate formats: "Real check digits: a GSTIN typo is caught here."
- Cross-check: "The form says 'Pvt. Ltd.', the certificate says 'PRIVATE LIMITED'. Same company, so it passes. Rules, not the LLM, made that call."
- Verdict: Approved, vendor ID created, welcome email.

## 1:20 Edge case: Konkan, personal bank account (70 s)

Run Konkan Facility Services. Open Read documents: the bank letter says **Asked the LLM** because the holder didn't match the form. "Before any check fails on something a local reader saw, the LLM reads it again, so a misread can't block a vendor." Then: "Every document is genuine. But the account belongs to Rajesh Patil, a person. That's how invoice-redirection fraud works." Open the email: one clear request, even though two checks found it. Click **Send the vendor's corrections**: attempt 2, only the bank letter changed, approved. Point at the attempt history.

## 2:30 Edge case: Sahyadri, borrowed GSTIN (60 s)

Run Sahyadri. "This one looks perfect. Valid GSTIN, right check digit, the certificate has their name." Open Cross-check: the PAN inside the GSTIN is someone else's. Open Registry: the GSTIN belongs to Sahyadri Castings. Rejected. Open the email: "We don't tell them which check caught them."

## 3:30 Edge case: Vindhya, shared bank account (30 s)

Run Vindhya Office Supplies. "Consistent documents, but its bank account already belongs to an existing vendor. Rejected and escalated."

## 4:00 Dashboard and judgement (45 s)

Back to the dashboard: status mix, history, most common problems. "Things the vendor can fix go back to the vendor; close calls go to a person (show the Approve / Reject panel on an internal-review run); hard stops are rejected. Local readers first, the LLM only when they can't prove a reading, and the rules decide, so every answer is repeatable and explainable. On the nine India scenarios, 38 of 40 documents are never sent to it. If the LLM is down, local readings are used as before and scans nobody can read go to a person."

## Backup runs for the live interview

- Coromandel: everything matches because the bank letter was edited to match. Open Read documents: the pasted account number is outlined. "The models never decide; this one asks a person to call the bank."
- Kaveri: the blurry cheque photo. Open Read documents: the values the LLM invented are struck through. "The LLM made up a company and an IBAN, a number Indian accounts don't even use; the scan-quality model refused to trust them."
- Dashboard, Riskiest: the risk score orders the queue; open the Models page to show each model's card, shadow challenger and drift. The first card is **Local reading first**: 38 of 40 documents read without the LLM, and why the LLM was asked for the others. (Its "same decisions as the LLM first" line says "to be re-measured" until the LLM readings of the new sample documents are recorded.)

- Yamuna Advisory: the PAN typed in the GSTIN box. The format row names it as a PAN and says where the GSTIN is. Then send corrections.
- Lotus Print Works: an invoice uploaded as bank proof.
- Nilgiri: a tilted scanned bank letter, read locally by Tesseract OCR. The card shows the OCR confidence that let it skip the LLM.
- Run Brightline a second time: caught as a duplicate of the vendor just approved.
- Fill in the form yourself with fields left blank: it lists what's missing.
- Alpenblick Consulting (Germany): a UK VAT number on a German company's form. The format row says the number is from the United Kingdom and asks for the German VAT ID, with an example. Then send corrections.
- Apex Office Supplies (US): the account already belongs to Summit Stationery (V-1031). Rejected; the vendor is not told why.
- Nordwerk Software (Germany) and Kestrel Facility Services (UK): the scanned happy path and the personal account, in another country's fields (IBAN; sort code).

## Vendor path (about 90 s, optional)

Show this after the staff story, in a private window so the staff session stays signed in.

1. On the sign-in page click **Vendor** (the demo vendor, `vendor@example.test`), or choose "Create an account" to show sign-up. Say: "Vendors sign up themselves. They see only their own submissions."
2. Start **Add your company**. The first field is **Country of registration**. Pick Germany and go to Tax: it asks for a German VAT ID, and Bank asks for an IBAN. Go back and pick India: a short notice says the German numbers were cleared, and Tax now asks for GSTIN and PAN. "The country decides the tax ID, the bank fields and the documents, and the server refuses another country's fields." Fill in Company, then Tax. Leave a tax ID with a typo. Point at **Pip**: it warns before sending. "Pip only advises. The rules decide after sending."
3. Ask Pip a question, for example "What is a GSTIN?" The answer is short and names its help section as a source chip. Then ask "Why did my check fail?" and show the refusal: Pip never explains how checks work.
4. Finish the form, upload the documents, and **Send**. Open the status page: "Received", then "Being checked", then an answer in plain words.
5. If a correction is asked for, send the fix from the portal. Mention that Pip's question router is a small network built in plain Python (85.6% on 90 questions kept apart, just above its bar), and open the Models page as staff to show its card, and the problem spotter's **shadow** card: good scores, but a plain logistic regression still beats it on the tax step, so it is not used.

## Outside checks, drafts and bank changes (about 90 s, optional)

Start the server with `VO_VERIFIERS=fake` so the answers are the same every time.

1. Open a run and show the **Outside checks** rows: "These ask free official services if an ID is real: EU VIES for a German VAT ID, Companies House for a UK company number, the IFSC directory for an Indian bank branch and GLEIF for an LEI. Each vendor is asked only about its own country's. A service only reports a fact. If it can't answer, the row says 'couldn't check' and a person looks. It never rejects anyone." Then open the Models page as admin and show the **Outside checks** table.
2. As the vendor, start **Add your company**, type a few fields, wait 2 seconds and reload. The form comes back. "Saved on the server, no files, deleted when you send or after 30 days."
3. As the vendor, open **Change bank details** and send a new account with a bank letter.
4. As a reviewer, open the request: the account shows only its last 4 characters. Tick **I called the vendor**, approve. "The old bank is still in use."
5. Try to confirm as the same reviewer: refused. Sign in as a second reviewer and confirm. "Two different people. Only now does the new account take effect."
6. Show **Expiring soon** on the dashboard, and say: "A daily job emails the vendor 30, 7 and 0 days before the insurance or the bank letter runs out."
