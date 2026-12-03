# ADR-0011: Country-aware onboarding

**Status:** Accepted (built 2026-12-03)
**Date:** 2026-12-03
**Deciders:** Yatin (owner)

Supersedes ADR-0009 (India-only vendors). Keeps ADR-0010 (IFSC auto-fill, bank name, account length) for Indian vendors, and ADR-0007 (outside checks only report facts) for every country.

## Context

ADR-0009 removed the US, the UK and Germany to keep the forms short. The buyer now wants those vendors back. The old way (before ADR-0009) spread the country rules over many files: the schema, the format rules, the bank hints, the documents, the forms and the Pip features each had their own list. That is why removing the countries took so many changes, and why adding them back the same way would be fragile.

## Decision

1. **One country table.** `backend/app/countries.py` lists the four countries (India, the United States, the United Kingdom, Germany). For each it says:
   - the tax fields (India: GSTIN and PAN; US: EIN; UK: UK VAT number; Germany: German VAT ID),
   - the bank fields (India: account number and IFSC; US: account number and ABA routing number; UK: account number and sort code, or an IBAN instead; Germany: IBAN, and an optional BIC),
   - the optional company fields (UK: the Companies House company number),
   - the documents, with the country's own names (India: GST registration certificate; US: Form W-9 or IRS EIN letter; UK: VAT registration certificate; Germany: VAT ID confirmation letter, and so on),
   - which outside checks apply (India: the IFSC directory; UK: Companies House; Germany: EU VIES; GLEIF for any LEI).
   Every rule, form and help text reads this table. `frontend/src/countries.json` is a copy written by `python -m scripts.export_countries`; `tests/test_countries.py` fails while the two differ.
2. **Every country has the same four document kinds** (tax certificate, incorporation certificate, bank letter, insurance certificate). Only the names, hints and when-needed rules differ. So the readers, the stored slots and the checks stay the same; only the labels change.
3. **The vendor chooses the country first.** It is the first field of the company step, and it is required. Changing it clears the tax and bank fields, the attached documents, their live checks and the "send for review" choices, and a short notice says what was cleared. The staff form and the drafts follow the same rule.
4. **The server decides, not the form.** The submission model refuses, with a 422 and a plain sentence, any field of another country (for example an IFSC for a German company). A document slot or a review request outside the country's list is refused too. A correction cannot change the country: a vendor who chose the wrong country starts a new submission.
5. **An empty country is India.** A run, draft or bank change stored with no country (from the India-only time, or from an API client that sends none) is read as Indian. This keeps every stored row working with no migration, and `audit` is untouched.
6. **The wrong country's tax ID is explained.** If a German company types a valid UK VAT number, the format row says the number is from the United Kingdom and asks for the German VAT ID, with an example. It does not ask the vendor to "correct the country", because the correction form has no country field.
7. **Outside checks return facts only** (ADR-0007). VIES and Companies House are back next to GLEIF and the IFSC directory. A miss or an outage sends the run to a reviewer; it never blocks or asks the vendor. Companies House needs an API key: in production the network proxy adds it, the code reads none, and tests use `VO_VERIFIERS=fake`.
8. **India stays as built.** GSTIN and PAN checks, the PAN-in-the-GSTIN-box message, IFSC auto-fill (`GET /api/portal/ifsc/{code}`), the bank name from the IFSC and the 9 to 18 digit account rule are unchanged.

## Options considered

**Go back to the code before ADR-0009.** Quick, but it brings back the scattered lists. **Not chosen.**

**One generic "tax ID" and "bank account" field for every country.** Short, but the checks would lose their check digits and the vendor would not know what to type. **Not chosen.**

**A country table on the server and a copy in the frontend, kept in step by a test.** **Chosen.** The frontend can't import Python, and the server must stay the judge.

## Consequences

- `app/legacy.py` is gone: the old EIN and VAT rules are real rules again.
- Old foreign rows from before ADR-0009 can now be corrected and their bank changes approved, like any new row.
- Five demo scenarios are back (10 to 14): a scanned German happy path, a UK personal account, a UK VAT number on a German form, a US account shared with an existing vendor, and an edited UK scan.
- The Pip help pages answer per country, and the Pip router learned the foreign questions again (retrained; it clears its bar). The problem spotter stays in shadow, as before this change.
- The vendor risk model has no country input. Its scores for US, UK and German vendors come from the same signals as Indian ones.
- Every new country needs: a row in `countries.py`, its validators in `ids.py` and `formats.js`, `export_countries`, help text, and a scenario.
