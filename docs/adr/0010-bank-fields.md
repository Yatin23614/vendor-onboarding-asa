# ADR-0010: Bank fields: IFSC auto-fill, bank name and account length

**Status:** Accepted (built 2026-12-02)
**Date:** 2026-12-02
**Deciders:** Yatin (owner)

Builds on ADR-0007 (outside checks only report facts) and ADR-0009 (India-only bank fields). Everything else in those records stands.

## Context

After ADR-0009 the bank part of the form has four fields: holder, bank name, account number and IFSC. The bank name was typed by hand and never checked, though the IFSC already says which bank and branch the account is at. Account numbers were only checked for 9 to 18 digits, while some banks use one fixed length.

## Decision

1. **The form fills the bank name from the IFSC.** Once the IFSC box holds a well-formed code, the form asks `GET /api/portal/ifsc/{code}` (vendors; staff use `GET /api/ifsc/{code}`, reviewer and up, for the "fill in a submission" form). The answer is only `{status: "found", bank, branch, city, state}`, or `{status: "not_found" | "unknown", message}` with a fixed plain message. The bank name is then shown read-only with the branch. When the code is not found or can't be checked, the vendor may type the bank name; it stays optional. The lookup is debounced, a newer code aborts an older request, and one narrow live region reads out the final answer.
2. **The code is checked before anything else.** The IFSC goes into the directory's URL, so the route accepts only exactly `[A-Z]{4}0[A-Z0-9]{6}` (ASCII, upper-cased, nothing trimmed or removed) and answers 422 otherwise, before any limit, cache or network. The answer reuses `verify.lookup` (its 24-hour cache, its 4-call limit and its retry). Each account may look up 120 codes an hour and 2 at once (429 after that; the form treats it as "couldn't check").
3. **A new rule, `bank_name:ifsc`** (`checks.check_bank_name`), runs on submissions and on bank changes. With a confirmed IFSC bank and a bank name on the form, they must name the same bank: the same words in the same order, ignoring case, punctuation, "the", "&"/"and", "co-operative" spelling and the legal form ("Ltd", "Limited"). No fuzzy score and no acronyms: "Bank of India" is not "State Bank of India" or "Central Bank of India". A different bank is a **review**; a lookup that couldn't be done is a **review** ("We couldn't confirm the bank"); not found, no bank name on the form, or no bank from the directory is **skipped**. Never a blocker and never a request to the vendor, so the vendor is never told. No row with the outside checks off, or for a sample run. The bank letter's bank name is not compared here (Step 3).
4. **Account-number length by bank** (`ids.BANK_ACCOUNT_LENGTHS`, keyed on the first 4 letters of the IFSC, mirrored in `formats.js`). A well-formed account number whose length its bank doesn't use is a **review** (`bank_format:account_length`), and the form shows a gentle hint that never blocks a step. The 9-to-18-digit rule stays a request to the vendor. An entry goes in only with a public source from the bank, RBI or NPCI that covers all of that bank's accounts. **The table is empty today**: the banks' own sites could not be fetched from the build environment, and what search showed covered only some accounts (HDFC Bank's page on personalised savings numbers speaks of "your 14-digit account number", while older HDFC accounts have 13 digits). The rule and its tests are in place; adding a sourced entry is a one-line change in both files.

## Options considered

**Type the bank name, check it later.** The vendor types what the IFSC already tells us, and a typo becomes a review. **Not chosen.**

**Fuzzy-match bank names.** "Bank of India" and "Indian Bank" score high and are different banks. A strict match costs only a review, while a loose one hides a real mismatch. **Not chosen.**

**Exact lengths from blogs and aggregator sites.** These disagree with each other and with the banks (13 or 14 digits for HDFC Bank). A wrong entry would send every account of that kind to a reviewer. **Not chosen.**

## Consequences

- One more outside call per well-formed IFSC typed, cached for 24 hours and limited per account.
- In `fake` mode the directory knows the made-up sample banks by their IFSC prefix (`verify/fake.py`), so the demo fills the bank name; any other code is confirmed without a bank, and the form lets the vendor type it.
- The IFSC verifier now keeps `bank` and `branch` in its detail; rows cached before that are read from the stored name ("BANK – BRANCH").
