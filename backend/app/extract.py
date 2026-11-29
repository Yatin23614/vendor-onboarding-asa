"""Reading a vendor's documents into fields.

1. Text PDFs: the text goes to the LLM, which says what the document really is and pulls out fields.
2. Scanned PDFs (no text layer): page images go to the LLM's vision input.
3. LLM down or unusable answer: a label-based reader handles text PDFs; scans are read by local
   OCR (Tesseract or RapidOCR) first. Only when nothing can read a scan does it go to a person.

Scans are also looked at as images (scan.py): how readable they are and whether part of the image
looks pasted in.

Answers are cached by file hash, so a demo run gives the same result every time.
"""

import datetime
import hashlib
import io
import json
import re
import threading
from pathlib import Path

import pdfplumber

from app import db, llm, scan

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


def pdf_text(path: Path) -> str:
    with pdfplumber.open(path) as pdf:
        return "\n".join((page.extract_text() or "") for page in pdf.pages).strip()


def page_images(path: Path, limit: int = 2) -> list[bytes]:
    import pypdfium2

    images = []
    pdf = pypdfium2.PdfDocument(str(path))
    for i in range(min(len(pdf), limit)):
        bitmap = pdf[i].render(scale=2).to_pil()
        buf = io.BytesIO()
        bitmap.save(buf, format="PNG")
        images.append(buf.getvalue())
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


def _clean_fields(doc_type: str, raw: dict | None) -> dict:
    allowed = FIELDS.get(doc_type, [])
    out = {}
    for key in allowed:
        value = (raw or {}).get(key)
        if value in (None, "", "null", "N/A"):
            continue
        value = str(value).strip()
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


def _cache_file() -> Path:
    return db.VAR / "extract_cache.json"


def _cache_get(key: str) -> dict | None:
    path = _cache_file()
    if not path.exists():
        return None
    with _cache_lock:
        return json.loads(path.read_text()).get(key)


def _cache_put(key: str, value: dict) -> None:
    path = _cache_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _cache_lock:
        data = json.loads(path.read_text()) if path.exists() else {}
        data[key] = value
        path.write_text(json.dumps(data, indent=1))


def extract(path: Path, declared_type: str) -> dict:
    """{detected_type, fields, method, readable, notes, scan}. `scan` is the image analysis
    (quality, signs of editing) for documents with no text layer, else None."""
    text = pdf_text(path)
    image = scan.analyse(path, db.VAR / "ela") if not text else None
    result = {**_read(path, declared_type, text), "scan": image}
    chance = (image or {}).get("unreadable_chance")
    if chance is not None and chance >= scan.unreadable_limit() and result["fields"]:
        # An LLM asked to read an unreadable image invents plausible values (seen in testing: a made-up
        # company and IBAN from a blurred cheque). Keep them visible, never use them.
        result = {**result, "fields": {}, "discarded_fields": result["fields"],
                  "notes": f"The scan-quality model gives this image a {chance:.0%} chance of being unreadable, so "
                           f"the values read from it were set aside, not used. {result['notes']}".strip()}
    return result


def _read(path: Path, declared_type: str, text: str) -> dict:
    digest = sha256(path)
    client = llm.client_from_env()
    cache_key = f"{digest}:{client.model if client else 'rules'}"
    cached = _cache_get(cache_key)
    if cached:
        return {**cached, "cached": True}

    result = None
    if client is not None:
        if text:
            answer = client.complete_json(SYSTEM, f"Declared by vendor as: {declared_type}\n\nDocument text:\n{text[:6000]}")
            method = "llm_text"
        else:
            answer = client.complete_json(SYSTEM, f"Declared by vendor as: {declared_type}. This is a scanned page.",
                                          images=page_images(path))
            method = "llm_vision"
        if answer and answer.get("document_type") in KNOWN_TYPES:
            doc_type = answer["document_type"]
            result = {"detected_type": doc_type, "fields": _clean_fields(doc_type, answer.get("fields")),
                      "method": method, "readable": True, "notes": str(answer.get("notes") or "")[:300]}

    why = f"LLM unavailable ({client.last_error or 'unusable answer'})" if client else "LLM switched off"
    if result is not None:
        _cache_put(cache_key, result)  # only model answers are cached; the fallback is cheap to redo
    elif text:
        doc_type = classify_by_text(text)
        result = {"detected_type": doc_type, "fields": read_labels(text, doc_type), "method": "rules_fallback",
                  "readable": True, "notes": f"{why}: read with the label reader instead."}
    else:
        result = _ocr_fallback(path, why)
    return {**result, "cached": False}


def _ocr_fallback(path: Path, why: str) -> dict:
    """A scan and no LLM: read the image with local OCR, then the label reader."""
    engine = scan.ocr_engine()
    read = scan.ocr(scan.page_image(path, scan.embedded_jpeg(path))) if engine else None
    if not read or not read[0].strip():
        return {"detected_type": "unknown", "fields": {}, "method": "none", "readable": False,
                "notes": f"Scanned document with no text layer, {why}, and no OCR engine could read it."}
    text, confidence = read
    doc_type = classify_by_text(text)
    return {"detected_type": doc_type, "fields": read_labels(text, doc_type), "method": f"ocr_{engine}",
            "readable": True, "ocr_confidence": round(confidence, 3),
            "notes": f"{why}: read from the image by {engine.capitalize()} OCR "
                     f"(average confidence {confidence:.0%}), then the label reader."}
