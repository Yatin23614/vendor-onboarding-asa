"""Reading a vendor's documents into fields: local readers first, the LLM last (ADR-0002).

1. Local reading. Text PDFs: the text layer and the label reader. Scans: local OCR (Tesseract or
   RapidOCR), then the label reader.
2. The confirmation gate (confirm.py): the local reading is used only if check digits, the vendor's
   form, the title and the image quality all back it up.
3. Anything unconfirmed goes to the LLM (text, or the page image for scans). If the LLM is down,
   the local reading is used as a fallback and the checks treat it as before; a scan nothing could
   read goes to a person.

VO_READ_MODE=llm_first restores the old order (LLM first, local readers only as a fallback). It is
kept for the side-by-side comparison in scripts/compare_read_modes.py.

Scans are also looked at as images (scan.py): how readable they are and whether part of the image
looks pasted in.

Answers are cached by file hash, so a demo run gives the same result every time.
"""

import datetime
import hashlib
import io
import json
import threading
import traceback
from pathlib import Path

import pdfplumber

import os

from app import confirm, db, llm, scan
from app.pdf_lock import serialized

FIELDS = {
    "tax_certificate": ["tax_id", "legal_name", "trade_name", "address", "registration_status", "issue_date"],
    "incorporation_certificate": ["legal_name", "registration_number", "incorporation_date", "jurisdiction"],
    "bank_letter": ["account_holder", "bank_name", "account_number", "iban", "ifsc", "routing_number",
                    "sort_code", "swift", "letter_date"],
    "insurance_certificate": ["insured_name", "policy_number", "insurer", "coverage_amount", "expiry_date"],
}
DATE_FIELDS = {"issue_date", "incorporation_date", "letter_date", "expiry_date"}
KNOWN_TYPES = list(FIELDS) + ["invoice", "other"]

SYSTEM = (
    "You read vendor onboarding documents for a procurement team. Reply with one JSON object only.\n"
    "Keys: document_type (one of: " + ", ".join(KNOWN_TYPES) + "), fields (object), notes (short string).\n"
    "Field names by document_type:\n" + "\n".join(f"- {k}: {', '.join(v)}" for k, v in FIELDS.items()) + "\n"
    "Rules: copy values exactly as printed (do not correct typos, do not guess). Dates as YYYY-MM-DD. "
    "Use null for anything not printed. A W-9 form, GST certificate or VAT registration certificate is a "
    "tax_certificate. A cancelled cheque or bank confirmation letter is a bank_letter. An invoice or quote is "
    "an invoice, even if it shows bank details."
)

TITLE_KEYWORDS = [
    ("invoice", ["tax invoice", "invoice no", "invoice number", "proforma invoice"]),
    ("bank_letter", ["bank account confirmation", "account confirmation", "cancelled cheque", "bankbestätigung"]),
    ("insurance_certificate", ["certificate of insurance", "certificate of liability insurance"]),
    ("incorporation_certificate", ["certificate of incorporation", "handelsregister", "registrar of companies"]),
    ("tax_certificate", ["registration certificate", "form w-9", "w-9", "vat registration", "umsatzsteuer",
                         "goods and services tax"]),
]

LABELS = {
    "tax_id": ["gstin", "gstin / uin", "employer identification number", "ein", "vat registration number",
               "vat number", "ust-idnr", "umsatzsteuer-identifikationsnummer"],
    "legal_name": ["legal name", "legal name of business", "name of company", "company name", "name"],
    "trade_name": ["trade name", "business name"],
    "address": ["address", "principal place of business", "registered office"],
    "registration_status": ["status"],
    "issue_date": ["date of issue", "issue date", "date of registration", "effective date", "date"],
    "registration_number": ["corporate identity number", "cin", "company number", "registration number", "hrb"],
    "incorporation_date": ["date of incorporation", "incorporated on"],
    "jurisdiction": ["jurisdiction", "state of incorporation", "register court"],
    "account_holder": ["account holder", "account name", "beneficiary", "kontoinhaber"],
    "bank_name": ["bank", "bank name"],
    "account_number": ["account number", "a/c no", "account no"],
    "iban": ["iban"],
    "ifsc": ["ifsc", "ifsc code"],
    "routing_number": ["routing number", "aba routing number", "aba"],
    "sort_code": ["sort code"],
    "swift": ["swift", "bic", "swift/bic"],
    "letter_date": ["date", "letter date"],
    "insured_name": ["insured", "named insured"],
    "policy_number": ["policy number", "policy no"],
    "insurer": ["insurer", "insurance company"],
    "coverage_amount": ["limit", "coverage", "each occurrence"],
    "expiry_date": ["expiry date", "policy expiry", "expiration date", "valid until"],
}

_cache_lock = threading.Lock()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


MAX_TEXT_PAGES = 20  # every document type is one or two pages; a long PDF is read from its start only


def pdf_text(path: Path) -> str:
    with pdfplumber.open(path) as pdf:
        return "\n".join((page.extract_text() or "") for page in pdf.pages[:MAX_TEXT_PAGES]).strip()


@serialized
def page_images(path: Path, limit: int = 2) -> list[bytes]:
    import pypdfium2

    images = []
    with pypdfium2.PdfDocument(str(path)) as pdf:
        for i in range(min(len(pdf), limit)):
            bitmap = scan.render_page(pdf[i], 2)  # PageTooLarge for a page too big to draw safely
            try:
                buf = io.BytesIO()
                bitmap.to_pil().save(buf, format="PNG")
                images.append(buf.getvalue())
            finally:
                bitmap.close()
    return images


def normalize_date(value) -> str | None:
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%d/%m/%Y", "%d.%m.%Y", "%m/%d/%Y"):
        try:
            return datetime.datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


MAX_FIELD_LENGTH = 200  # longer than any real value (the longest address in the samples is 66 characters)


def _field_text(value) -> str | None:
    """A field value as text, or None if it isn't a single printed value. A list, an object or true/false
    from the model used to become text like "['a', 'b']" and reach the rules."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)  # 5000000.0 -> "5000000"
    if isinstance(value, int):
        return str(value)
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())  # line breaks and runs of spaces become one space
    if value.casefold() in ("", "null", "none", "n/a"):
        return None
    return value if len(value) <= MAX_FIELD_LENGTH else None


def _clean_fields(doc_type: str, raw) -> dict:
    """Only the fields this document type has, each a single value as text. Anything else from the model
    (a list or object where a value belongs, an over-long value, `fields` not an object) is left out:
    a missing field is asked for or reviewed, a malformed one could mislead a rule."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key in FIELDS.get(doc_type, []):
        value = _field_text(raw.get(key))
        if value is None:
            continue
        out[key] = normalize_date(value) if key in DATE_FIELDS else value
    return {k: v for k, v in out.items() if v}


def classify_by_text(text: str) -> str:
    head = text[:400].lower()
    for doc_type, keywords in TITLE_KEYWORDS:
        if any(k in head for k in keywords):
            return doc_type
    return "other"


def read_labels(text: str, doc_type: str) -> dict:
    lines = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        label, _, value = line.partition(":")
        label = label.strip().lower()
        lines.setdefault(label, value.strip())
        for part in label.split("/"):  # bilingual labels: "Kontoinhaber / Account Holder"
            lines.setdefault(part.strip(), value.strip())
    raw = {}
    for field in FIELDS.get(doc_type, []):
        for alias in LABELS.get(field, []):
            if alias in lines and lines[alias]:
                raw[field] = lines[alias]
                break
    return _clean_fields(doc_type, raw)


# The answer cache (ADR-0003) is a table in the system of record, so every app server shares it and
# two runs saving at once can't overwrite each other: a key is written once, and the first answer wins.
# A JSON file of answers in the data folder (LEGACY_CACHE: the old cache, or the recorded sample answers
# the Docker image seeds) is imported once per database, without replacing anything already stored.
LEGACY_CACHE = "extract_cache.json"
_imported: set[tuple] = set()


def _import_legacy_cache() -> None:
    path = db.VAR / LEGACY_CACHE
    if not path.exists():
        return
    where = (db.url() or str(db.db_path()), str(path), path.stat().st_mtime_ns)
    if where in _imported:
        return
    with _cache_lock:
        if where not in _imported:
            store_answers(json.loads(path.read_text()))
            _imported.add(where)


def store_answers(answers: dict[str, dict]) -> int:
    """Save readings by cache key; keys already stored are left as they are. Returns how many were new."""
    added = 0
    for key, value in answers.items():
        cursor = db.conn().execute(
            "INSERT INTO extraction_cache (key, value, created_at) VALUES (?, ?, ?) ON CONFLICT (key) DO NOTHING",
            (key, db.dumps(value), db.now()))
        added += max(cursor.rowcount or 0, 0)
    return added


def stored_answers() -> dict[str, dict]:
    _import_legacy_cache()
    return {r["key"]: db.loads(r["value"]) for r in db.conn().execute("SELECT key, value FROM extraction_cache")}


def _cache_get(key: str) -> dict | None:
    _import_legacy_cache()
    row = db.conn().execute("SELECT value FROM extraction_cache WHERE key = ?", (key,)).fetchone()
    return db.loads(row[0]) if row else None


def _cache_put(key: str, value: dict) -> None:
    store_answers({key: value})


def read_mode() -> str:
    """VO_READ_MODE if set; otherwise local-first only while its card is live, i.e. while every sample
    scenario gave identical decisions in both orders (scripts/compare_read_modes.py)."""
    mode = os.environ.get("VO_READ_MODE")
    if mode in ("local_first", "llm_first"):
        return mode
    from app.ml import cards

    return "local_first" if cards.live("local_first_reading") else "llm_first"


def extract(path: Path, declared_type: str, sub: dict | None = None, today=None, mode: str | None = None) -> dict:
    """{detected_type, fields, method, reader, readable, notes, scan, confirmed_by, escalated_because}.
    `scan` is the image analysis (quality, signs of editing) for documents with no text layer, else None.
    Without the submission (`sub`) nothing can be confirmed, so the LLM reads first."""
    too_long = scan.too_many_pages(path)
    if too_long:
        # Not parsed, not drawn, never sent to the LLM: a person looks at it (the `readable` check asks for review).
        return {"detected_type": "unknown", "fields": {}, "method": "none", "readable": False, "scan": None,
                "reader": "local", "confirmed_by": [], "escalated_because": [], "cached": False,
                "notes": f"Document not read: {too_long}. A person must look at it."}
    text = pdf_text(path)
    if not text:
        too_large = scan.first_page_too_large(path)
        if too_large:
            # Never drawn, never sent to the LLM: a person looks at it (the `readable` check asks for review).
            return {"detected_type": "unknown", "fields": {}, "method": "none", "readable": False, "scan": None,
                    "reader": "local", "confirmed_by": [], "escalated_because": [], "cached": False,
                    "notes": f"Scanned document not read: {too_large}. A person must look at it."}
    image = scan.analyse(path) if not text else None
    mode = mode or read_mode()
    if mode == "local_first" and sub is not None:
        result = _cascade(path, declared_type, text, image, sub, today)
    else:
        result = _read(path, declared_type, text)
    result = {**result, "scan": image}
    chance = (image or {}).get("unreadable_chance")
    if chance is not None and chance >= scan.unreadable_limit() and result["fields"]:
        # An LLM asked to read an unreadable image invents plausible values (seen in testing: a made-up
        # company and IBAN from a blurred cheque). Keep them visible, never use them.
        result = {**result, "fields": {}, "discarded_fields": result["fields"],
                  "notes": f"The scan-quality model gives this image a {chance:.0%} chance of being unreadable, so "
                           f"the values read from it were set aside, not used. {result['notes']}".strip()}
    return result


def read_local(path: Path, text: str) -> dict:
    """The local readers only: never calls a network service."""
    if text:
        doc_type = classify_by_text(text)
        return {"detected_type": doc_type, "fields": read_labels(text, doc_type), "method": "local_text",
                "readable": True, "notes": "Read from the text layer by the label reader."}
    return _ocr_fallback(path, None)


def _cascade(path: Path, declared_type: str, text: str, image: dict | None, sub: dict, today) -> dict:
    import datetime

    today = today or datetime.date.today()
    local = read_local(path, text)
    gate = confirm.confirm(declared_type, local, sub, image, today, scan.unreadable_limit())
    if gate["ok"]:
        return {**local, "reader": "local", "cached": False, "confirmed_by": gate["confirmed_by"],
                "escalated_because": [],
                "notes": f"{local['notes']} Used without the LLM: " + ", ".join(gate["confirmed_by"]) + "."}

    answer = _ask_llm(path, declared_type, text)
    because = gate["escalated_because"]
    if answer is not None:
        return {**answer, "reader": "llm", "confirmed_by": [], "escalated_because": because,
                "local_reading": local.get("fields") or {},
                "notes": (f"Asked the LLM because {'; '.join(because)}. " + (answer.get("notes") or "")).strip()}
    # LLM unavailable: the local reading is all there is, exactly as before local-first.
    fallback = _fallback(path, text, _why_not_llm(), local)
    return {**fallback, "reader": "local", "confirmed_by": [], "escalated_because": because, "cached": False}


def prompt_version() -> str:
    """Short hash of the reading prompt. Part of the cache key, so a changed prompt reads every
    document afresh instead of serving answers the old prompt gave."""
    return hashlib.sha256(SYSTEM.encode()).hexdigest()[:8]


def cache_key_for(document_sha256: str, model: str) -> str:
    return f"{document_sha256}:{model}:p{prompt_version()}"


def _record_call(client, method: str, document_sha256: str, usable: bool) -> str:
    """One row per LLM request (ADR-0002 monitoring): how long it took, how it ended, the tokens used.
    A failure is quiet for the vendor (the local reader takes over), so this is where it shows."""
    call = getattr(client, "last_call", None) or {}
    outcome = call.get("outcome", "ok")
    if outcome == "ok" and not usable:
        outcome = "unusable"  # valid JSON, but not a document type the app knows
    try:
        db.conn().execute(
            "INSERT INTO llm_calls (at, model, prompt_version, method, outcome, attempts, duration_ms, prompt_tokens, "
            "completion_tokens, document_sha256) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (db.now(), client.model, prompt_version(), method, outcome, call.get("attempts", 1),
             call.get("duration_ms", 0), call.get("prompt_tokens"), call.get("completion_tokens"), document_sha256))
    except Exception:  # monitoring must never break reading a document
        traceback.print_exc()
    return outcome


def ask_model(client, system: str, path: Path, declared_type: str, text: str) -> tuple[dict | None, str]:
    """One request, exactly as the app sends it: the page's text if it has any, else its images.
    Also used by scripts.eval_extract to test a prompt the same way."""
    if text:
        answer = client.complete_json(system, f"Declared by vendor as: {declared_type}\n\nDocument text:\n{text[:6000]}")
        return answer, "llm_text"
    answer = client.complete_json(system, f"Declared by vendor as: {declared_type}. This is a scanned page.",
                                  images=page_images(path))
    return answer, "llm_vision"


_problem = threading.local()  # why this thread's latest LLM request gave no answer, for the notes


def _why_not_llm() -> str:
    if llm.client_from_env() is None:
        return "LLM switched off"
    return f"LLM unavailable ({getattr(_problem, 'text', None) or 'unusable answer'})"


def _ask_llm(path: Path, declared_type: str, text: str) -> dict | None:
    """The LLM's reading (cached by file hash, model and prompt), or None if there is no usable answer.
    Skipped without a call while the LLM is paused after repeated failures (llm.Breaker)."""
    _problem.text = None
    client = llm.client_from_env()
    if client is None:
        return None
    digest = sha256(path)
    cache_key = cache_key_for(digest, client.model)
    cached = _cache_get(cache_key)
    if cached:
        return {**cached, "cached": True}
    gate = llm.breaker(client.model)
    paused = gate.allow()
    if paused:
        _problem.text = paused
        return None
    answer, method = ask_model(client, SYSTEM, path, declared_type, text)
    usable = bool(answer) and answer.get("document_type") in KNOWN_TYPES
    outcome = _record_call(client, method, digest, usable)
    gate.record(outcome, client.last_error)
    if not usable:
        _problem.text = client.last_error or "unusable answer"
        return None
    doc_type = answer["document_type"]
    result = {"detected_type": doc_type, "fields": _clean_fields(doc_type, answer.get("fields")),
              "method": method, "readable": True, "notes": str(answer.get("notes") or "")[:300]}
    _cache_put(cache_key, result)  # only model answers are cached; local reading is cheap to redo
    return {**result, "cached": False}


def _fallback(path: Path, text: str, why: str, local: dict | None = None) -> dict:
    if text:
        local = local or read_local(path, text)
        return {**local, "method": "rules_fallback", "notes": f"{why}: read with the label reader instead."}
    if local is None:
        return _ocr_fallback(path, why)
    return {**local, "notes": f"{why}: {local['notes'][0].lower()}{local['notes'][1:]}"}


def _read(path: Path, declared_type: str, text: str) -> dict:
    """The old order: the LLM first, local readers only if it fails."""
    answer = _ask_llm(path, declared_type, text)
    if answer is not None:
        return {**answer, "reader": "llm", "confirmed_by": [], "escalated_because": []}
    return {**_fallback(path, text, _why_not_llm()), "reader": "local", "confirmed_by": [], "escalated_because": [],
            "cached": False}


def _ocr_fallback(path: Path, why: str | None) -> dict:
    """Read a scan with local OCR, then the label reader. `why` explains why the LLM didn't read it
    (None when OCR is simply the first reader tried)."""
    engine = scan.ocr_engine()
    try:
        read = scan.ocr(scan.page_image(path, scan.embedded_jpeg(path))) if engine else None
    except (scan.OcrFailed, scan.PageTooLarge) as failure:  # unreadable, so a person looks at it; never an error for the whole run
        reason = f", {why}," if why else ""
        return {"detected_type": "unknown", "fields": {}, "method": "none", "readable": False,
                "notes": f"Scanned document with no text layer{reason} and OCR could not read it: {failure}."}
    if not read or not read[0].strip():
        reason = f", {why}," if why else ""
        return {"detected_type": "unknown", "fields": {}, "method": "none", "readable": False,
                "notes": f"Scanned document with no text layer{reason} and no OCR engine could read it."}
    text, confidence = read
    doc_type = classify_by_text(text)
    return {"detected_type": doc_type, "fields": read_labels(text, doc_type), "method": f"ocr_{engine}",
            "readable": True, "ocr_confidence": round(confidence, 3),
            "notes": (f"{why}: read" if why else "Read") + f" from the image by {engine.capitalize()} OCR "
                     f"(average confidence {confidence:.0%}), then the label reader."}
