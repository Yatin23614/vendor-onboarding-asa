"""The live document check: a quick, advisory look at one file while the vendor fills in the form (ADR-0008).

It answers three things in plain words: can we read it, is it the kind of document the vendor chose, and does
it look current. Nothing else.

- **Advisory only.** It never approves, rejects or creates a run. When the vendor sends the form, the full
  checks run again on the server from the file itself; whatever this check said is never trusted.
- **Local readers only.** The text layer and the label reader, local OCR for scans, and the scan-quality model.
  No LLM: an LLM answer would be cached (fields read from a document the vendor hasn't sent), and it would spend
  the free-tier quota real runs need. With nothing to fail, ADR-0002's "re-read before a check fails" rule has
  nothing to protect here.
- **Nothing kept.** The bytes live in a private temp folder for the length of the check and are deleted after.
  No file store, no answer cache, no draft, no run, no audit line. The ELA picture `scan.analyse` would save is
  thrown away.
- **Vendor-safe answers.** The answer is built from a fixed list of reasons (REASONS) and nothing else: no
  field values, no detected type, no filename, no scores. Signals that mean something only to a fraud reviewer
  (an edited-looking scan, a bank letter dated in the future) are not reasons: those documents answer "ok",
  exactly like a clean one, so the answer can't be used to tune a forgery. The full checks still see them.
"""

import datetime
import logging
from pathlib import Path

from app import checks, confirm, extract, scan
from app.schema import DOC_LABELS

log = logging.getLogger(__name__)

OK, NEEDS_ATTENTION, COULD_NOT_READ = "ok", "needs_attention", "could_not_read"
STATUSES = (OK, NEEDS_ATTENTION, COULD_NOT_READ)

# Every sentence a vendor can get from this check. Tests check each one against Pip's BANNED words.
REASONS = {
    "blurry_or_dark": "The scan looks blurry, too dark or faded. A sharper scan, or the PDF you got from the "
                      "issuer, works best.",
    "cut_off_or_rotated": "The page looks cut off or turned. Please make sure the whole page is straight and "
                          "in view.",
    "wrong_type": "This doesn't look like the kind of document you chose. Please check it is the right file.",
    "cant_read_text": "We couldn't read the text on this file. You can upload a clearer copy, or send it and a "
                      "person will read it.",
    "looks_expired": "This document looks out of date. Please upload a current one if you have it.",
    "page_missing": "Some details we expect on this document are missing. A page may be missing.",
    "too_big": "This file is larger than 10 MB. Please choose a smaller file.",
    "wrong_format": "This file isn't a PDF. Please choose a PDF file (a scan saved as PDF is fine).",
}
# What the scan-quality model's problem words mean for the vendor.
_PROBLEM_REASON = {
    "blurry": "blurry_or_dark", "too dark": "blurry_or_dark", "faded or low contrast": "blurry_or_dark",
    "washed out by glare": "blurry_or_dark", "tilted": "cut_off_or_rotated",
    "hardly any text visible (cut off or faded)": "cut_off_or_rotated",
}
# A bank letter shows at least one of these, or the letter isn't complete enough to pay into.
_ACCOUNT_KEYS = ("account_number", "iban")


def answer(status: str, codes: list[str]) -> dict:
    """The whole response: a status and reasons from REASONS. Built here only, so nothing else can slip in."""
    assert status in STATUSES
    unique = list(dict.fromkeys(codes))
    return {"status": status, "reasons": [{"code": c, "text": REASONS[c]} for c in unique]}


def _scan_reasons(image: dict) -> list[str]:
    codes = [_PROBLEM_REASON[p] for p in image.get("problems") or [] if p in _PROBLEM_REASON]
    return codes or ["blurry_or_dark"]


def _expired(doc_type: str, fields: dict, today: datetime.date) -> bool:
    """The same limits the full checks use: an insurance expiry before today, a bank letter older than
    checks.BANK_LETTER_MAX_AGE_DAYS. A date in the future is not "expired" (and says nothing else either)."""
    if doc_type == "insurance_certificate":
        expiry = checks._date(fields.get("expiry_date"))
        return expiry is not None and expiry < today
    if doc_type == "bank_letter":
        letter = checks._date(fields.get("letter_date"))
        return letter is not None and (today - letter).days > checks.BANK_LETTER_MAX_AGE_DAYS
    return False


def check(path: Path, doc_type: str, today: datetime.date | None = None) -> dict:
    """The advisory answer for one PDF on disk, declared as `doc_type`. Never raises: anything that goes wrong
    reads as "couldn't read", and the log names the error's class only (messages can carry paths or text)."""
    if doc_type not in DOC_LABELS:
        raise ValueError("unknown document type")
    try:
        return _check(path, doc_type, today or checks.today())
    except Exception as error:
        log.warning("Live document check failed: %s", type(error).__name__)
        return answer(COULD_NOT_READ, ["cant_read_text"])


def _check(path: Path, doc_type: str, today: datetime.date) -> dict:
    # Size first, before anything is drawn (the same page-size and image-size caps as a real run).
    if scan.first_page_too_large(path):
        return answer(COULD_NOT_READ, ["cant_read_text"])
    text = extract.pdf_text(path)
    image = scan.analyse(path, save=lambda *_: None) if not text else None  # the ELA picture is never stored
    reading = extract.read_local(path, text)
    fields = reading.get("fields") or {}

    if image is not None:
        chance = image.get("unreadable_chance")
        if chance is not None and chance >= scan.unreadable_limit():
            # The same veto as a real run: nothing read from an unreadable image counts.
            return answer(COULD_NOT_READ if not fields else NEEDS_ATTENTION, _scan_reasons(image))
    if not reading.get("readable") or not (fields or reading.get("detected_type") not in (None, "unknown")):
        return answer(COULD_NOT_READ, ["cant_read_text"])

    codes: list[str] = []
    if reading.get("detected_type") != doc_type:
        codes.append("wrong_type")
    else:
        missing = [f for f in confirm.REQUIRED.get(doc_type, []) if not fields.get(f)]
        if doc_type == "bank_letter" and not any(fields.get(k) for k in _ACCOUNT_KEYS):
            missing.append("account")
        if missing:
            codes.append("page_missing")
        if _expired(doc_type, fields, today):
            codes.append("looks_expired")
    confidence = reading.get("ocr_confidence")
    if confidence is not None and confidence < confirm.OCR_MIN_CONFIDENCE:
        codes.append("cant_read_text")
    return answer(NEEDS_ATTENTION if codes else OK, codes)
