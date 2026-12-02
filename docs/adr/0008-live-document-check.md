# ADR-0008: A live document check on upload: advisory, local-only, never stored

**Status:** Accepted (built 2026-12-02)
**Date:** 2026-12-02
**Deciders:** Yatin (owner)

Builds on ADR-0002 (local readers first), ADR-0006 (vendor portal) and ADR-0007 (drafts). The core rule stays the same: readers read, **rules decide**.

## Context

A vendor found out that a file was wrong (a blurry photo, an invoice sent as bank proof, an old certificate) only after sending, when the run came back asking for a correction. That costs days. We want to tell them at once, while they are still on the Documents step, and let them either upload a better file or say "this is correct, please have a person look".

Constraints:
- The check must never decide anything, and the vendor must not be able to skip a check by claiming the file was fine.
- Nothing about the file may be kept before the vendor presses Send (the same promise as drafts: no files).
- It must not reveal fraud, sanctions, duplicate, editing or registry checks, nor hint how to get past them.
- It must not use up the free-tier LLM quota that real runs need, and one vendor must not be able to load the server.

## Decision

**A vendor-only route, `POST /api/portal/documents/check`** (multipart: `file` and `doc_type`). It answers `ok`, `needs_attention` or `could_not_read`, with reasons from a fixed list (`doccheck.REASONS`): blurry or too dark, cut off or turned, not the kind of document chosen, can't read the text, looks out of date, a page may be missing, larger than 10 MB, not a PDF. The answer holds nothing else: no field values, no detected type, no filename, no scores.

**Local readers only.** The text layer and the label reader, local OCR for scans, the scan-quality model, and the same limits the full checks use (insurance expired before today, bank letter older than 365 days, `confirm.REQUIRED` fields present, OCR confidence of at least 0.75). No LLM:
- an LLM answer is cached (`extraction_cache`), so fields read from a file the vendor has not sent would be stored;
- every call spends the free-tier quota that real runs share;
- ADR-0002's rule "re-read with the LLM before a check fails" protects decisions, and this check makes none.
The cost is that an odd layout the label reader can't place may get "doesn't look like the kind of document you chose". The vendor can still send it, and the full checks (with the LLM) decide.

**Nothing is kept.** The bytes go to a private temporary folder for the length of the check and are deleted after, with Starlette's own spooled copy. No file store, no answer cache, no draft, no run, no audit line (like Pip's hints, it is advice, not an action on a record). `scan.analyse` is called with a `save` that throws the ELA picture away. The browser keeps the result in React state only.

**Fraud signals answer "ok".** An edited-looking scan, a bank letter dated in the future, someone else's GSTIN, a shared account: the live check answers exactly as it does for a clean file (tested byte for byte). Telling a vendor "this looks edited" would teach a forger what to fix. The full checks still see all of it.

**The vendor's choice is carried, the result is not.** "This is correct, send it for review" (or "Send for review anyway") becomes `document_reviews: {<doc_type>: {review_requested: true, note}}` in the submission: strict (only `true`, no extra keys, a note of at most 300 characters). The live check result is never sent. On Send the server runs every check again from the file, and adds one review row per requested document (`vendor_asked_review:<doc_type>`, never a blocker) with the note for staff. A correction that replaces a file drops that file's old request; drafts never keep one.

**Limits.** 30 checks an hour and 2 at once per vendor, 2 at once per process (a check waits at most 10 seconds for a slot), then a plain 429 that says the form can still be sent. The upload guard lists the route at one file plus 1 MB; the page-size and image-size caps from `scan.py` apply before anything is drawn. Logs name an error's class only, never the file's name or content.

**Never a blocker in the interface.** Next and Send are never stopped by a result. "Check and send" lists the documents that need a look and what the vendor chose.

## Options considered

### Option A: No live check; wait for the run (before)
**Cons:** the vendor learns about a blurry photo days later. **Not chosen.**

### Option B: Run the full pipeline on upload
**Pros:** the most accurate answer.
**Cons:** it would create runs or store files before Send, call outside services, and spend LLM quota on every attach; and it would show fraud and duplicate results to the vendor early. **Rejected.**

### Option C: Local readers, then the LLM for anything negative (ADR-0002's order)
**Pros:** fewer false "wrong type" answers on odd layouts.
**Cons:** stores LLM readings before Send and spends shared quota for advice. **Not chosen.** Revisit if many vendors send correct files that the label reader can't place; the fix then is a better local reader, not the LLM.

### Option D: Trust a passed live check and skip it on Send
**Cons:** a vendor could forge "ok". **Rejected:** the server always recomputes.

## Consequences

- Easier: most file problems are fixed before Send, so fewer runs come back for corrections.
- Easier to trust: one fixed list of sentences, each tested against Pip's banned words and a list of internal words.
- Harder: the advice can disagree with the final decision in both directions (an odd layout flagged locally but read fine by the LLM; a forged scan that looks "ok"). The page says it is advice and that every file is checked again on Send.
- The limits are per process, like Pip's: with several worker processes, each keeps its own count.
- Out of scope: images (JPEG, PNG). The final submit takes PDFs only, so the check says "not a PDF" too.
