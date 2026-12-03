# ADR-0012: Authenticity checks: signatures, editing traces, reuse across applicants and a shadow score

**Status:** Accepted (built 2026-12-03)
**Date:** 2026-12-03
**Deciders:** Yatin (owner)

Builds on ADR-0002 (readers read, rules decide), ADR-0007 (rows that only report facts) and ADR-0008 (the live document check, which this does not touch).

## Context

The checks so far test what a document *says* (names, numbers, dates against the form and the registry). A forger who types the right values into a convincing file passes all of them. The one image check we had, error-level analysis (ADR-0002 era, `scan.py`), only sees a piece pasted into a JPEG scan. We want the file itself to be questioned too:

- a GST certificate downloaded from the GST portal is digitally signed: is the signature real, and was the file changed after signing?
- was the file made or saved by a design or photo editor (Canva, Photoshop, GIMP, online PDF editors), or saved again on top of the original?
- did another applicant already send the same file (one company's certificate reused as another's)?
- does it look handwritten-on, or like a smooth image-generator picture rather than a scan?

Constraints: the vendor must never learn which of these caught them (`decide.py`, Pip's `BANNED` words); nothing may block or reject on its own, because each signal has honest innocent causes; and models may only flag (CLAUDE.md).

## Decision

**A new reader, `backend/app/authenticity.py`, run by the full pipeline only** (in the documents stage, after reading). The vendor's live upload check (`doccheck.py`) never calls it, so a vendor can't probe it before sending. The readers produce facts; `checks.check_authenticity` turns them into rows. Every row is `passed`, `review` or `skipped`: never `failed`, never a blocker, never a request to the vendor. The vendor sees only "Being checked" and the usual "our team is checking a few details" email.

| Row | Facts it reads | Review when |
|---|---|---|
| `signature:<doc>` | pyHanko validation of each embedded CMS signature against pinned roots, offline (no OCSP/CRL fetching) | the signed bytes don't match (`invalid`), the signature does not cover the entire current file (`changed`, including later signatures, timestamps or trailing bytes; ADR-0013), or the signer doesn't chain to a pinned root (`untrusted`). Unsigned: a skipped row on the tax certificate only ("normal for a scan, counts for nothing") |
| `editing_software:<doc>` | PDF Producer / Creator / decoded XMP; the scan's EXIF Software, XMP and Photoshop (APP13) blocks; `%%EOF` count (a linearized file's extra one is not counted); ModDate vs CreationDate | a design, photo or online editor is named (not Acrobat, Word or Distiller: real issuers use those); the PDF was saved again as an incremental update; or its creation and modification dates differ. A signed file's own extra save and new date are judged by the signature row instead |
| `file_reuse:<doc>` | the file's sha256 (from `documents`); a hash of its normalised text (typed PDFs); a 256-bit difference hash of page 1 (scans), kept in the new `document_fingerprints` table | another vendor sent the same bytes, the same text, or a picture within 20 of 256 bits. The same vendor never counts: same run chain, same portal account, same tax ID, or the same company name (`names.compare`). The reason names only the other run and vendor ID |
| `authenticity_model:<doc>` | the learned score below | only once its card is live, and then only when it flags |

**The learned score** (`models/document_authenticity.json`): a plain-Python logistic regression in the existing card framework over eight measurements: paper grain (residual against a 3x3 median, paper pixels only), the JPEG luminance quantisation level, ELA spread (`scan.ela_score`), whether there is a text layer, the number of fonts, the share of ink in long thin pen strokes (joined ink pieces that are wide, tall and mostly empty), exactly flat patches on a grainy page, and "a picture with no grain". It is trained on synthetic pages made by `scripts/make_samples.py` (`authenticity_variants`): an original PDF and a genuine scan against an editor remake (mixed fonts, a patched value), a scan with a pasted-in value, a scan with pen marks, and a smooth generator-like render. The bar (`scripts/train_models.py`): held-out AUC 0.9, catch 80%, false flags at most 5% **and at least 200 labelled real documents**. It clears the synthetic part easily (AUC 1.0) and has no real documents, so it ships in **shadow**: the run page shows its score to staff and it adds no row.

**Trust root.** `app/trust/test_gstn_ca.pem` is a synthetic test CA ("Test GSTN CA") made by `python -m scripts.make_samples authenticity`; its private key is never written to disk. `VO_SIGNATURE_ROOTS` (PEM paths, comma-separated) replaces it. **A real deployment must pin the official GSTN / issuer roots there**; with the test root, a genuine GSTN-signed certificate would read as `untrusted` (review), never as passed.

**Demo scenario 15** (Tapti Precision Tools): a GST certificate signed by the test CA, then saved again with a line added. Everything else is in order, so the run waits on review with one row, `signature:tax_certificate`. The other 14 scenarios give the same decisions and the same failing rows as before (their files carry no signature, no editor name and one save each; a test checks every sample document stays clean, and that no two samples of different vendors share a fingerprint).

## Consequences

- Each document costs about 0.1 s more per run (most of it the scan measurements; typed pages skip them).
- Staff see a "The file itself" block on each document in the run view; viewers see the reuse row too, which is why its reason carries run and vendor IDs only.
- pyHanko (with pyhanko-certvalidator, cryptography and asn1crypto) is now a core dependency in `requirements.txt`. Without it, a signed file gets a skipped "not checked" row.
- Bank-detail change requests (`bank_changes.py`) do not run these readers yet.

## Honest limits

- **Synthetic training data.** The score has only ever seen our own fakes; on real documents its numbers mean little. That is why it stays in shadow until real labelled documents clear the bar. The pen-stroke measure would also see a genuine handwritten signature on a bank letter as "pen marks".
- **Flags, not proof.** Every signal has innocent causes: a vendor who "printed to PDF" in an online tool, a scan app that names itself, a certificate re-downloaded and re-saved. Hence review rows only.
- **Metadata can be stripped or faked.** A careful forger removes the Producer line; the absence of an editor name proves nothing.
- **The reuse check compares only what this installation has seen**, holds every fingerprint in the database (a linear scan over picture hashes, fine for thousands of documents, not millions), and an edited copy of someone else's certificate has different text, so it is not "the same text".
- **Revocation is not checked** (no OCSP/CRL fetching), so a revoked signing certificate still reads as intact.
- No pretrained image-generator detector: the free ones need PyTorch and a large model download, too heavy for this image; skipped deliberately.
