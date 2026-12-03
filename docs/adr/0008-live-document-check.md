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

**A vendor-only route, `POST /api/portal/documents/check`** (multipart: `file` and `doc_type`). It answers `ok`, `needs_attention` or `could_not_read`, with reasons from a fixed list (`doccheck.REASONS`): blurry or too dark, cut off or turned, not the kind of document chosen, can't read the text, looks out of date, a page may be missing, larger than 10 MB, not a PDF. The sentences are filled only from fixed lists: the kind of document the reader found ("This looks like a tax registration certificate, but you attached it as the bank letter"), and the names of missing details ("We couldn't find the account number"). A file the reader can't place gets "We couldn't tell that this is a bank letter". The vendor needs this to fix their own file, and it is no risk signal. The answer holds nothing else: no field values, no filename, no scores, and still nothing about edited-looking scans.

**Local readers only.** The text layer and the label reader, local OCR for scans, the scan-quality model, and the same limits the full checks use (insurance expired before today, bank letter older than 365 days, `confirm.REQUIRED` fields present, OCR confidence of at least 0.75). No LLM:
- an LLM answer is cached (`extraction_cache`), so fields read from a file the vendor has not sent would be stored;
- every call spends the free-tier quota that real runs share;
- ADR-0002's rule "re-read with the LLM before a check fails" protects decisions, and this check makes none.
The cost is that an odd layout the label reader can't place may get "We couldn't tell that this is a ...". The vendor can still send it, and the full checks (with the LLM) decide.

**Nothing is kept.** The bytes go to a private temporary folder (mode 700) for the length of the check and are deleted after, with Starlette's own spooled copy of a large upload. For a scan, Tesseract also gets the page image in its own private temporary folder, deleted when the OCR call ends. No file store, no answer cache, no draft, no run, no audit line (like Pip's hints, it is advice, not an action on a record). The browser keeps the result in React state only.

**Image quality only.** A scan gets `scan.quality`: the quality model's chance and problem words, nothing else. Error-level analysis (the editing check) never runs on a live check, so the work a check does, and the time it takes, are the same for an edited scan and a clean one (tested by counting calls, not by a clock).

**Each check runs in its own child process.** A PDF of more than 20 pages is refused before anything parses it (the page count comes from the page tree alone; `extract.extract` uses the same cap, so a run sends such a file to a person unread). Then the check runs in a freshly spawned process with a 1 GB address-space limit and a 20-second limit. The child has its own process group, so a kill also stops an OCR process it started. It is killed when it runs over, when it runs out of memory (a decompression bomb: a small PDF whose content stream inflates to hundreds of MB), or when the vendor goes away (a closed tab or a replaced file). The answer is then "couldn't read". The child's answer is rebuilt from the fixed lists, so nothing else can come back. Because pdfium and OCR run in the child, the server's own threads don't run them for a live check.

**Fraud signals answer "ok".** An edited-looking scan, a bank letter dated in the future, someone else's GSTIN, a shared account: the live check answers exactly as it does for a clean file (tested byte for byte). Telling a vendor "this looks edited" would teach a forger what to fix. The full checks still see all of it.

**The vendor's choice is carried, the result is not.** "This is correct, send it for review" (or "Send for review anyway") becomes `document_reviews: {<doc_type>: {review_requested: true, note}}` in the submission: strict (a boolean only, no extra keys, a note of at most 300 characters). The live check result is never sent. On Send the server runs every check again from the file, and adds one review row per requested document (`vendor_asked_review:<doc_type>`, never a blocker). The row's reason is fixed text; the vendor's note is kept in its evidence and shown apart on the run page, labelled as the vendor's words, so free text from a vendor never reads as if the app had written it.

On a correction, a request carries over with a file the vendor keeps, and the correction form shows it with a Withdraw button, which sends `{review_requested: false}`. A file replaced in the correction drops its old request unless the vendor asks again. Drafts never keep a request.

**Limits.** 30 checks an hour and 2 at once per vendor, 2 at once per process. A check waits at most 10 seconds for a slot, on the event loop and before its upload is read, so waiting holds neither a worker thread nor the file in memory; then a plain 429 says the form can still be sent. The upload guard lists the route at one file plus 1 MB; the page-count, page-size and image-size caps from `scan.py` apply before anything is drawn. Logs name an error's class only, never the file's name or content.

**In the browser.** Checks run one at a time. Each has its own abort and gives up after 30 seconds, so a hung check never holds up the files behind it. Replacing or removing a file aborts its check. A short "busy" answer right after a replace (the server is still ending the old check) is retried twice. One live region, outside the step, announces each result, and "Check and send" lists files still being checked.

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
- Each live check starts a Python process (about 0.3 to 1 s). That is the price of a hard memory and time limit.
- The final run still reads documents in the server's own threads (`pipeline._executor`, 4 at once), with the page-count cap but without a child process or a memory limit. Moving that reading into a child process too is a follow-up.
- Out of scope: images (JPEG, PNG). The final submit takes PDFs only, so the check says "not a PDF" too.
