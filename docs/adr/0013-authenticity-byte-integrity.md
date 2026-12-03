# ADR-0013: Preserve signed bytes and inspect decoded metadata

**Status:** Accepted
**Date:** 2026-12-03

## Context

ADR-0012 promises that a passed signature means nothing changed after signing. A valid CMS signature can cover an earlier PDF revision while pyHanko reports no meaningful document modification. Appended comments or other trailing bytes still change the file. Git's automatic Windows line-ending conversion also damages signed PDFs and their byte offsets.

PDF XMP metadata can be compressed and XML namespace prefixes can vary. Searching the raw PDF for a few fixed prefixes misses otherwise ordinary editor metadata.

## Decision

- Only a valid, trusted signature covering the entire current file reports `intact`. A valid signature with partial coverage reports `changed` and asks staff to review. This conservative rule also reviews later signatures and archival timestamp updates; it does not prove malicious editing.
- Mark PDF files as binary in Git so every checkout preserves the committed bytes. Existing sample files and the synthetic public trust root stay unchanged.
- Preserve LF in the LightGBM text model, whose tree sizes also depend on byte offsets, and read and write model-card JSON as UTF-8 on every platform.
- Read the catalog's decoded XMP stream and identify CreatorTool and Producer by namespace URI, for both elements and attributes. Keep the original metadata sources as fallbacks. XML parsing is limited to packets of at most one million bytes and rejects entity or document type declarations.
- Any difference between creation and modification timestamps is a review signal, including small or backwards differences. Signing's own timestamp is judged by the signature row. Timestamp differences can be innocent.
- Add regression coverage for appended bytes, compressed XMP with alternate prefixes, and text or perceptual reuse across different applicants without an exact file match.
- Serialize native PDFium operations across application threads with one process-wide reentrant lock, and close documents and bitmaps before leaving it. Concurrent background authenticity checks otherwise can crash inside the native renderer. Isolated upload checks keep their existing separate processes; their implementation is unchanged.
- Give each local file writer a unique temporary file before atomic publication. Two concurrent runs saving the same content-addressed registry snapshot must not race over one shared `.part` file. A synchronized two-writer regression covers this case.

Readers still report facts and deterministic rules still create only passed, review or skipped rows. No new route or vendor-visible reason is introduced. Staff copy acknowledges that editing traces can have innocent causes.

## Limits

This does not establish real GSTN issuer trust: production must replace the synthetic Test GSTN CA with official issuer roots. Revocation is still unchecked. The synthetic authenticity classifier stays in shadow and never approves or rejects. Metadata can be stripped or forged; the absence of a trace proves nothing.
