# Vendor sign-up, vendor portal and the helper pet: spec

**Date:** 2026-12-01. **Decided by:** Yatin (owner), answering four questions.

## Why

Today only procurement staff can enter a vendor, and the staff have to type the vendor's details for them. Vendors know their own details best. They should be able to sign up, enter their own company, and get help at every step. That help should come before they submit, so fewer submissions come back for corrections.

## Decisions

1. **Vendors sign up themselves.** There is a new `vendor` role, separate from the staff ladder (viewer < reviewer < admin).
   - A vendor sees only their own submissions.
   - A vendor never sees internal checks, scores, model outputs or reasons. They see only what the vendor-facing messages (the outbox) already say.
   - Staff accounts are still made only by an admin. This changes one line of the 2026-11-29 login spec: "No vendor logins" no longer holds.
2. **The vendor portal** has three parts:
   - a step-by-step "Add your company" form: Company → Tax → Bank → Contact and spend → Documents → Check and send;
   - a list of the vendor's submissions;
   - a status page for each submission.
   When a correction is asked for, the vendor can send the fix from the portal.
3. **A helper pet ("Pip")** sits beside the form. It reacts to each step, warns about likely problems before the vendor sends, and answers questions.
   - It uses **two small neural networks**, both built and trained in this project:
     - **Problem spotter:** the chance that the step being filled in will need a correction.
     - **Question router:** which topic a typed question is about.
   - It also uses a **RAG LLM**: it finds the relevant passages in the app's own help pages, and the LLM answers only from them, naming its source.
4. **The pet only helps.** It never approves, rejects or decides anything. Its warnings are advice, and the deterministic rules still decide after sending (the core rule in CLAUDE.md).
   - The pet never mentions fraud, sanctions, registry look-ups, risk scores or why any check failed.
   - It reads only what this vendor typed and the help pages, never stored runs or other vendors.

## Exact values

| Setting | Value |
|---|---|
| Sign-up fields | name, company name, email, password (same rules: ≥ 12 characters, not equal to the email) |
| Sign-up switch | on unless `VO_VENDOR_SIGNUP=0` |
| Sign-up limit | 5 sign-up attempts per client IP per hour → HTTP 429 "Too many sign-ups from here. Try again later." |
| Duplicate email at sign-up | 409 "An account with this email already exists. Sign in instead." (accepted leak, limited by the sign-up limit) |
| Demo vendor (demo mode only) | `vendor@example.test` / `demo-password-vendor`, company "Demo Vendor Pvt Ltd" |
| Vendor status words | Received · Being checked · We need something from you · Approved · Not approved |
| Pet questions | max 500 characters; 20 questions per account per 10 minutes → 429 |
| Pet warning | shown when the problem spotter is live and its chance for the step is ≥ 0.5 |
| Retrieval | help pages split at `## ` headings; BM25 (k1 1.5, b 0.75); top 3; below the score floor → "I don't know that one yet. Ask the procurement team." with no LLM call |
| Answer length | at most 80 words, plain English, with its sources |
| Router bar to go live | held-out accuracy ≥ 0.85 and macro-F1 ≥ 0.80 |
| Spotter bar to go live | held-out AUC ≥ 0.85 for every step, and not more than 0.01 below a logistic baseline on the same split |
| Without the LLM (`VO_LLM=off` or service down) | the pet shows the best help passage itself, with its source |

## Out of scope

Email verification, invitations, password reset by email, a vendor editing a submission after sending it (they can only answer a correction request), and the pet speaking aloud.
