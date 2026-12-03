# ADR-0009: India-only vendors

**Status:** Superseded by [ADR-0011](0011-country-aware-onboarding.md) on 2026-12-03 (was Accepted, built 2026-12-02)
**Date:** 2026-12-02
**Deciders:** Yatin (owner)

Changes parts of ADR-0002 (the confirmation gate table) and ADR-0007 (which outside services are asked). Everything else in those records stands.

> This record is kept for its history. Since ADR-0011 the US, the UK and Germany are onboarded again, from one country table; `app/legacy.py` is gone.

## Context

The case study is about Indian vendors. The prototype also took vendors from the United States, the United Kingdom and Germany, each with its own tax ID (EIN, UK VAT, German VAT), bank codes (routing number, sort code, IBAN), documents and outside service (EU VIES, Companies House). That made every form longer, every rule have four branches, and the demo spend time on countries the buyer does not have. Companies House also needed a key, which was the one secret the app depended on.

The owner decided: **remove the other countries completely.**

## Decision

1. **New input is India-only.** The submission, draft, correction and bank-change models accept `country: "IN"` only. A missing country becomes India; any other country is refused with a 422 at `country`. The registered address's country (`company.address.country`) follows the same rule. The bank has four fields: holder, bank name, account number (9 to 18 digits) and IFSC. IBAN, routing number, sort code, bank country and SWIFT are gone; an old draft or a client that still sends them has those keys ignored.
2. **The validators left are Indian:** GSTIN, PAN, IFSC, account number, and the optional LEI. EIN, UK and German VAT, IBAN, ABA routing, sort code and the UK company number are deleted from `ids.py` and `formats.js`.
3. **The wrong kind of number in the GSTIN box is named.** If the GSTIN box holds a PAN, CIN or Udyam number, the format row says which one it is and where the GSTIN is (this replaces the "UK VAT number in a German form" story).
4. **Outside checks are GLEIF and the IFSC directory only.** The VIES and Companies House verifiers, their fakes, their Models page rows and e2e checks are deleted. No key is needed any more.
5. **Old records still open.** Runs, vendors, drafts and bank changes stored for UK, German and US vendors are read as stored: run pages, the dashboard, the vendor list, the bank-change queue and the vendor portal show them with their country and bank. A recheck still reproduces their old decision: `app/legacy.py` keeps the old well-formedness rules for EIN and UK/German VAT, used only by the registry check, and a run stored with no country keeps having no format rule (the GSTIN rule applies only to `"IN"`). A run waiting for a reviewer can still be approved or rejected.
6. **Old records cannot change.** A correction to an old non-Indian run, and a bank change for a non-Indian vendor, get a plain 409 that says it can no longer be changed here and names the procurement contact; the portal and the staff run page show a notice instead of the correction form, and the demo's "send the vendor's corrections" gets the same 409. A bank-change request made for a non-Indian vendor before this change and still open can be **rejected, but not approved or applied**: both steps answer with a plain 409 and the old bank stays in use. Nothing is migrated or rewritten; `audit` is untouched.
7. **The demo scenarios keep their stories with Indian vendors:** a personal account in a person's name (Konkan), a PAN typed as the GSTIN (Yamuna), a bank account shared with an existing vendor (Vindhya), an edited bank-letter scan (Coromandel) and a happy-path scanned letter (Nilgiri).

## Options considered

**Keep the countries but hide them.** Less work, but every rule, form and test still carries four branches, and the key stays. **Not chosen.**

**Migrate old rows to India.** Would change stored decisions and the audit story. **Not chosen.** Old rows are evidence and stay as they were.

**A lenient "legacy" input model for old rows.** Not needed: read paths only load stored JSON and never re-validate it, so old rows open as stored. Only the registry recheck needed the old ID rules, and that lives in `app/legacy.py`.

## Consequences

- Shorter forms (no country select) and simpler rules; `bank_country` and the IBAN/routing/sort branches are gone.
- The Pip help pages, eval cases and problem-spotter features are India-only, and the models were retrained (the risk model lost its "bank abroad" group; its AUC is 0.71).
- `tests/test_legacy_data.py` stores UK, German and US rows as the old code wrote them and checks each read path, recheck, review and the 409s.
- **A fresh database and data folder are needed after this change.** The seeded vendor master is written only into an empty database, so an older database keeps the old seed (V-1017 with a US bank) and the Vindhya scenario is approved instead of rejected. Seeded rows are not upserted, because that would rewrite the old foreign vendors as Indian ones. The README and the demo script say so; `docker compose down -v` gives a fresh volume.
- The Docker entrypoint merges newly recorded LLM readings into an existing data folder on every start (it used to copy them only once), so new sample readings reach an old volume.
- Indian runs stored before this change hold `bank.bank_country: "IN"`, which the Bank model now drops. A correction compares only today's bank and contact fields (plus any key the newer submission still holds), so dropping it is not logged as a bank change and does not force a second reviewer.
- `app/legacy.py` exists only so old runs recheck the same way. It can go when there are no non-Indian runs left.
