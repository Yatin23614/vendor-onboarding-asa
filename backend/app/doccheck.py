"""The live document check: a quick, advisory look at one file while the vendor fills in the form (ADR-0008).

It answers three things in plain words: can we read it, is it the kind of document the vendor chose, and does
it look current. Nothing else.

- **Advisory only.** It never approves, rejects or creates a run. When the vendor sends the form, the full
  checks run again on the server from the file itself; whatever this check said is never trusted.
- **Local readers only.** The text layer and the label reader, local OCR for scans, and the scan-quality model.
  No LLM: an LLM answer would be cached (fields read from a document the vendor hasn't sent), and it would spend
  the free-tier quota real runs need. With nothing to fail, ADR-0002's "re-read before a check fails" rule has
  nothing to protect here.
- **Nothing kept.** The bytes live in a private temp folder for the length of the check and are deleted after
  (Tesseract's page image sits in its own private temp folder for the length of the OCR call). No file store, no
  answer cache, no draft, no run, no audit line.
- **Image quality only.** Scans get `scan.quality`: the quality model and nothing else. No error-level analysis
  runs, so the work and the time a check takes don't depend on whether a scan looks edited.
- **Bounded.** A PDF of more than `scan.MAX_PAGES` pages is refused before anything parses it. Each check runs in
  its own child process (`run_isolated`) with a memory limit and a time limit; the child is killed (with any OCR
  process it started) when it runs over or the vendor goes away, and the answer is then "couldn't read".
- **Vendor-safe answers.** The answer is built from fixed sentences (REASONS) and a few fixed words (the kind of
  document the reader found, the names of missing details) and nothing else: no field values, no filename, no
  scores. Saying "this looks like an insurance certificate" or "we couldn't find the letter date" helps the vendor fix
  their own file and tells a forger nothing. Signals that mean something only to a fraud reviewer
  (an edited-looking scan, a bank letter dated in the future) are not reasons: those documents answer "ok",
  exactly like a clean one, so the answer can't be used to tune a forgery. The full checks still see them.
"""

import asyncio
import datetime
import logging
import multiprocessing
import os
import signal
import time
from pathlib import Path

from app import checks, confirm, countries, extract, scan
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
    "too_many_pages": "This file has more pages than we expect for this document. Please send only the pages of "
                      "this document.",
    "wrong_format": "This file isn't a PDF. Please choose a PDF file (a scan saved as PDF is fine).",
}
# Fixed words for details a document can be missing. Only these ever reach the vendor.
FIELD_WORDS = {
    "tax_id": "the tax ID (GSTIN)", "legal_name": "the company's legal name",
    "account_holder": "the account holder's name", "letter_date": "the date of the letter",
    "insured_name": "the name of the insured company", "expiry_date": "the expiry date",
    "account": "the account number",
}
EXPIRED = {
    "insurance_certificate": "The cover on this insurance certificate looks out of date. Please upload a current "
                             "one if you have it.",
    "bank_letter": "This bank letter is more than 12 months old. Please upload a recent one.",
}
# What the scan-quality model's problem words mean for the vendor.
_PROBLEM_REASON = {
    "blurry": "blurry_or_dark", "too dark": "blurry_or_dark", "faded or low contrast": "blurry_or_dark",
    "washed out by glare": "blurry_or_dark", "tilted": "cut_off_or_rotated",
    "hardly any text visible (cut off or faded)": "cut_off_or_rotated",
}
# A bank letter shows at least one of these, or the letter isn't complete enough to pay into.
_ACCOUNT_KEYS = ("account_number", "iban")


def _valid_detail(detail) -> bool:
    """Detail is only ever words from the fixed lists: `chosen` and `found` are document types, `missing` are keys
    of FIELD_WORDS."""
    if detail is None:
        return True
    if not isinstance(detail, dict) or set(detail) - {"chosen", "found", "missing"}:
        return False
    if detail.get("chosen") is not None and detail["chosen"] not in DOC_LABELS:
        return False
    if detail.get("found") is not None and detail["found"] not in DOC_LABELS:
        return False
    missing = detail.get("missing", [])
    return isinstance(missing, list) and all(m in FIELD_WORDS for m in missing)


def _field_words(key: str, country: str) -> str:
    if key == "tax_id":
        return f"the tax ID ({countries.tax_label(country)})"
    return FIELD_WORDS[key]


def _text(code: str, detail: dict | None, country: str = countries.DEFAULT) -> str:
    """The sentence for one reason, filled only from the fixed lists (the document names are the vendor's
    country's, from app/countries.py). Without detail it is the plain sentence."""
    detail = detail or {}
    chosen = countries.doc_label(country, detail["chosen"]) if detail.get("chosen") in DOC_LABELS else None
    found = countries.doc_label(country, detail["found"]) if detail.get("found") in DOC_LABELS else None
    if code == "wrong_type" and chosen:
        if found and found != chosen:
            return (f"This looks like {checks._a(found)}, but you attached it as the {checks._lower(chosen)}. "
                    f"Please attach the {checks._lower(chosen)} here.")
        return (f"We couldn't tell that this is {checks._a(chosen)}. Please check it is the right file: it should "
                f"be the {checks._lower(chosen)} itself.")
    if code == "page_missing" and detail.get("missing"):
        names = [_field_words(m, country) for m in dict.fromkeys(detail["missing"])]
        listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        return f"We couldn't find {listed} on this document. A page may be missing, or the scan may be cut off."
    if code == "looks_expired" and detail.get("chosen") in EXPIRED:
        return EXPIRED[detail["chosen"]]
    return REASONS[code]


def answer(status: str, codes: list[str], detail: dict | None = None, country: str = countries.DEFAULT) -> dict:
    """The whole response: a status and reasons from REASONS (filled from the fixed lists). Built here only, so
    nothing else can slip in."""
    assert status in STATUSES
    assert _valid_detail(detail)
    assert country in countries.CODES
    unique = list(dict.fromkeys(codes))
    return {"status": status, "reasons": [{"code": c, "text": _text(c, detail, country)} for c in unique]}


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


def check_parts(path: Path, doc_type: str, today: datetime.date | None = None) -> tuple[str, list[str], dict | None]:
    """The advisory answer as (status, reason codes, detail). Never raises: anything that goes wrong reads as
    "couldn't read", and the log names the error's class only (messages can carry paths or text)."""
    if doc_type not in DOC_LABELS:
        raise ValueError("unknown document type")
    try:
        return _check(path, doc_type, today or checks.today())
    except Exception as error:
        log.warning("Live document check failed: %s", type(error).__name__)
        return COULD_NOT_READ, ["cant_read_text"], None


def check(path: Path, doc_type: str, today: datetime.date | None = None, country: str = countries.DEFAULT) -> dict:
    """The advisory answer for one PDF on disk, declared as `doc_type`, in the words of the vendor's country."""
    return answer(*check_parts(path, doc_type, today), country=country)


def _check(path: Path, doc_type: str, today: datetime.date) -> tuple[str, list[str], dict | None]:
    # Size first, before anything is parsed or drawn (the same page-count, page-size and image-size caps as a run).
    if scan.too_many_pages(path):
        return COULD_NOT_READ, ["too_many_pages"], None
    if scan.first_page_too_large(path):
        return COULD_NOT_READ, ["cant_read_text"], None
    text = extract.pdf_text(path)
    image = scan.quality(path) if not text else None  # quality only: never the editing check
    reading = extract.read_local(path, text)
    fields = reading.get("fields") or {}

    if image is not None:
        chance = image.get("unreadable_chance")
        if chance is not None and chance >= scan.unreadable_limit():
            # The same veto as a real run: nothing read from an unreadable image counts.
            return (COULD_NOT_READ if not fields else NEEDS_ATTENTION), _scan_reasons(image), None
    if not reading.get("readable") or not (fields or reading.get("detected_type") not in (None, "unknown")):
        return COULD_NOT_READ, ["cant_read_text"], None

    codes: list[str] = []
    found = reading.get("detected_type")
    detail: dict = {"chosen": doc_type}
    if found != doc_type:
        codes.append("wrong_type")
        if found in DOC_LABELS:
            detail["found"] = found
    else:
        missing = [f for f in confirm.REQUIRED.get(doc_type, []) if not fields.get(f)]
        if doc_type == "bank_letter" and not any(fields.get(k) for k in _ACCOUNT_KEYS):
            missing.append("account")
        if missing:
            codes.append("page_missing")
            detail["missing"] = [m for m in missing if m in FIELD_WORDS]
        if _expired(doc_type, fields, today):
            codes.append("looks_expired")
    confidence = reading.get("ocr_confidence")
    if confidence is not None and confidence < confirm.OCR_MIN_CONFIDENCE:
        codes.append("cant_read_text")
    return (NEEDS_ATTENTION if codes else OK), codes, (detail if codes else None)


# ------------------------------------------------------------------ one check, in its own process

CHECK_SECONDS = 20                     # a scan with OCR takes about 1 s; past this the child is killed
CHECK_MEMORY_BYTES = 1024 * 1024 * 1024  # address space; a normal check peaks near 130 MB
_spawn = multiprocessing.get_context("spawn")  # a fresh interpreter: no locks or threads copied from the server


def _child(sender, path: str, doc_type: str, today: str, memory: int) -> None:
    """Runs in the child process. Its own process group, so a kill also stops an OCR process it started."""
    try:
        os.setpgrp()
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
        status, codes, detail = check_parts(Path(path), doc_type, datetime.date.fromisoformat(today))
        sender.send({"status": status, "codes": codes, "detail": detail})
    except BaseException as error:  # MemoryError included: the parent answers "couldn't read"
        log.warning("Live document check child failed: %s", type(error).__name__)
    finally:
        sender.close()


def _kill(process) -> None:
    if process.pid is None:
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.kill()
        except Exception:
            pass
    process.join(timeout=2)


def _rebuilt(message, country: str = countries.DEFAULT) -> dict:
    """The child's answer, rebuilt from the fixed lists: anything else becomes "couldn't read"."""
    if (isinstance(message, dict) and message.get("status") in STATUSES and isinstance(message.get("codes"), list)
            and all(c in REASONS for c in message["codes"]) and _valid_detail(message.get("detail"))):
        return answer(message["status"], message["codes"], message.get("detail"), country=country)
    return answer(COULD_NOT_READ, ["cant_read_text"], country=country)


async def run_isolated(path: Path, doc_type: str, gone=None, seconds: float | None = None,
                       memory: int | None = None, country: str = countries.DEFAULT) -> dict:
    """`check` in a child process with a memory limit and a time limit. Waits on the event loop (no worker thread).
    `gone` is an async callable that says the vendor went away: the child is then killed at once. On a timeout, a
    kill, a crash or running out of memory the answer is "couldn't read"."""
    if doc_type not in DOC_LABELS:
        raise ValueError("unknown document type")
    seconds = CHECK_SECONDS if seconds is None else seconds
    memory = CHECK_MEMORY_BYTES if memory is None else memory
    receiver, sender = _spawn.Pipe(duplex=False)
    process = _spawn.Process(target=_child, args=(sender, str(path), doc_type, checks.today().isoformat(), memory),
                             daemon=True)
    message = None
    try:
        process.start()
        sender.close()
        deadline = time.monotonic() + seconds
        while True:
            if receiver.poll():
                try:
                    message = receiver.recv()
                except (EOFError, OSError):
                    pass
                break
            if not process.is_alive() or time.monotonic() >= deadline:
                break
            if gone is not None and await gone():
                break
            await asyncio.sleep(0.05)
    finally:
        _kill(process)
        receiver.close()
    return _rebuilt(message, country)
