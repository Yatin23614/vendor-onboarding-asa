"""The vendor portal: a vendor submits and follows their own submissions, and nothing else.

A vendor sees a run only if they made it through this portal (runs.owner_user_id). Any other run id,
including a staff run, answers 404 "Not found", never 403, so ids can't be probed. Answers hold five plain
status words and the emails already sent to the vendor: safe progress labels, never raw checks, scores, stages or reasons."""

import asyncio
import shutil
import tempfile
import time
import threading
from collections import deque
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app import auth, bank_changes, countries, db, decide, doccheck, drafts, ids, intake, reminders, site, tracking, verify
from app.schema import DOC_LABELS

router = APIRouter(prefix="/api/portal")

RECEIVED, CHECKING, NEEDS_YOU, APPROVED, NOT_APPROVED = (
    "Received", "Being checked", "We need something from you", "Approved", "Not approved")
NOT_FOUND = HTTPException(404, "Not found")


def _stages_done(run_id: str) -> int:
    return db.conn().execute("SELECT COUNT(*) FROM events WHERE run_id = ? AND state = 'done'",
                             (run_id,)).fetchone()[0]


def status_word(run: dict) -> str:
    """The vendor-facing state of a run. `run` has status, pending_kind and id; `stages_done` may be given."""
    status = run["status"]
    if status == "approved":
        return APPROVED
    if status == "rejected":
        return NOT_APPROVED
    if status == "pending" and run.get("pending_kind") == "vendor_action":
        return NEEDS_YOU
    if status == "running":
        done = run["stages_done"] if "stages_done" in run else _stages_done(run["id"])
        return CHECKING if done else RECEIVED
    return CHECKING  # internal review, or a run that hit an error and waits for a person


PROBLEM_LINE = "We're looking into a problem with your submission."


def status_line(run: dict) -> str | None:
    """A plain line that replaces the usual one for the status word, or None for the usual one. A run that hit
    a process error still says "Being checked", but tells the vendor we know about the problem."""
    return PROBLEM_LINE if run["status"] == "error" else None


_ask_text = decide.ask_text  # the email and the status page use one rule (final review M8)


def asks(result: dict | None) -> list[str]:
    """What the vendor must fix or send, in the words the email uses (one per group, as decide.decide makes
    them). An ask whose words could name an internal check becomes "Please check <field>". Shown on the
    status page whether or not an email could be sent."""
    out, seen = [], set()
    for check in (result or {}).get("checks") or []:
        group = check.get("group") or check["id"]
        if check.get("result") == "failed" and check.get("severity") == "fixable" and group not in seen:
            seen.add(group)
            out.append(_ask_text(check))
    return out


# The fields of the vendor's correction form (frontend/src/pages/portal/patch.js FIELDS), as submission paths.
# test_portal keeps the two lists equal.
CORRECTION_FIELDS = (
    "company.legal_name", "company.trade_name", "company.entity_type", "company.address.line1",
    "company.address.city", "company.address.state", "company.address.postal_code", "company.registration_number",
    "tax.tax_id", "tax.pan", "bank.account_holder", "bank.bank_name", "bank.account_number", "bank.ifsc",
    "bank.routing_number", "bank.sort_code", "bank.iban", "bank.swift", "contact.name", "contact.email",
    "contact.phone", "category", "annual_spend_usd")

# A fixable check and the form fields and documents its ask is about. Keys ending in ":" match by prefix, and the
# rest of the id is the document type (doc_present:bank_letter) or the bank field (bank_format:iban).
_ASKED = {
    "tax_id_format": (["tax.tax_id"], []), "pan_format": (["tax.pan"], []),
    "phone": (["contact.phone"], []), "email": (["contact.email"], []),
    "company_number_format": (["company.registration_number"], []), "lei_format": (["company.lei"], []),
    "name:tax_certificate": (["company.legal_name"], ["tax_certificate"]),
    "name:incorporation_certificate": (["company.legal_name"], ["incorporation_certificate"]),
    "name:insurance_certificate": ([], ["insurance_certificate"]),
    "tax_id:certificate": (["tax.tax_id"], ["tax_certificate"]),
    "gst_state": (["tax.tax_id", "company.address.state"], []),
    "holder:form": (["bank.account_holder"], []),
    "holder:bank_letter": (["bank.account_holder"], ["bank_letter"]),
    "bank_letter_date": ([], ["bank_letter"]), "insurance_expiry": ([], ["insurance_certificate"]),
}


def asked_about(result: dict | None) -> dict:
    """{"fields": [...], "documents": [...]}: the correction-form fields and documents the asks are about, so the
    form can point at them (walkthrough 13). Built from the same rows as `asks` (failed and fixable) and nothing
    else, so it never hints at a review, blocker or outside check. Fields the correction form doesn't have
    (the LEI, the country) are left out; the ask's own words still name them."""
    fields, documents = [], []
    for check in (result or {}).get("checks") or []:
        if check.get("result") != "failed" or check.get("severity") != "fixable":
            continue
        ident = check["id"]
        if ident == "required_fields":
            paths, docs = list((check.get("evidence") or {}).get("missing") or []), []
        elif ident.split(":")[0] in ("doc_present", "doc_type", "scan_quality"):
            paths, docs = [], [ident.split(":", 1)[1]]
        elif ident.startswith("bank_format:"):
            paths, docs = ["bank." + ident.split(":", 1)[1]], []
        else:
            paths, docs = _ASKED.get(ident, ([], []))
        fields += [p for p in paths if p in CORRECTION_FIELDS and p not in fields]
        documents += [d for d in docs if d in DOC_LABELS and d not in documents]
    return {"fields": fields, "documents": documents}


MAX_IN_PROGRESS = 3
MAX_PER_DAY = 10
TOO_MANY = "You have sent a lot today. Try again tomorrow, or wait for your earlier submissions to finish."


def _check_not_flooding(user: dict) -> None:
    """At most 3 of the vendor's runs in progress, and 10 submissions in a calendar day (UTC, auth's clock)."""
    c = db.conn()
    busy = c.execute("SELECT COUNT(*) FROM runs WHERE owner_user_id = ? AND (status = 'running' OR "
                     "(status = 'pending' AND pending_kind = 'internal_review'))", (user["id"],)).fetchone()[0]
    midnight = auth._now().replace(hour=0, minute=0, second=0, microsecond=0)
    today = c.execute("SELECT COUNT(*) FROM runs WHERE owner_user_id = ? AND created_at >= ?",
                      (user["id"], auth._stamp(midnight))).fetchone()[0]
    if busy >= MAX_IN_PROGRESS or today >= MAX_PER_DAY:
        raise HTTPException(429, TOO_MANY)


def _own_row(run_id: str, user: dict):
    row = db.conn().execute("SELECT id, created_at, status, pending_kind, vendor_name, superseded_by, submission "
                            "FROM runs WHERE id = ? AND owner_user_id = ?", (run_id, user["id"])).fetchone()
    if row is None:
        raise NOT_FOUND
    return row


@router.post("/runs", status_code=201)
async def submit(request: Request, user: dict = Depends(auth.require_vendor)):
    _check_not_flooding(user)
    return {"run_id": await intake.new_run(request, actor=user["email"], owner_user_id=user["id"],
                                           default_legal_name=user.get("company_name"))}


@router.get("/runs")
def list_runs(user: dict = Depends(auth.require_vendor)):
    rows = db.conn().execute("SELECT id, created_at, status, pending_kind, vendor_name FROM runs "
                             "WHERE owner_user_id = ? AND superseded_by IS NULL ORDER BY created_at DESC, id DESC",
                             (user["id"],)).fetchall()
    out = []
    for row in rows:
        word = status_word(dict(row))
        out.append({"id": row["id"], "vendor_name": row["vendor_name"], "created_at": row["created_at"],
                    "status_word": word, "needs_you": word == NEEDS_YOU})
    return out


def _newest_in_chain(row, user: dict) -> str:
    """The newest run that replaced this one (the end of the superseded_by chain), within the vendor's own runs."""
    run_id, seen = row["superseded_by"], {row["id"]}
    while run_id not in seen:
        seen.add(run_id)
        nxt = db.conn().execute("SELECT superseded_by FROM runs WHERE id = ? AND owner_user_id = ?",
                                (run_id, user["id"])).fetchone()
        if nxt is None or not nxt[0]:
            break
        run_id = nxt[0]
    return run_id


@router.get("/contact")
def contact(_user: dict = Depends(auth.require_vendor)):
    """The procurement team's address, shown on the status page and under Pip's "ask the procurement team"."""
    return {"email": site.procurement_contact()}


@router.get("/runs/{run_id}")
def get_run(run_id: str, user: dict = Depends(auth.require_vendor)):
    row = _own_row(run_id, user)
    if row["superseded_by"]:
        # A correction replaced it (a link in an older message): the owner is sent on to the newest run.
        return {"moved_to": _newest_in_chain(row, user)}
    messages = db.conn().execute("SELECT at, subject, body FROM outbox WHERE run_id = ? ORDER BY id",
                                 (run_id,)).fetchall()
    word = status_word(dict(row))
    needed, about, country, asked_review = [], {"fields": [], "documents": []}, None, []
    if word == NEEDS_YOU:
        found = db.conn().execute("SELECT result, submission FROM runs WHERE id = ?", (run_id,)).fetchone()
        result = db.loads(found["result"]) if found["result"] else None
        needed, about = asks(result), asked_about(result)
        # The vendor's own country, so the correction form shows that country's fields, hints and documents.
        submitted = db.loads(found["submission"]) or {}
        country = (submitted.get("company") or {}).get("country") or "IN"
        # The vendor's own "please have a person look" requests, so the correction form can withdraw them.
        asked_review = sorted(k for k, v in (submitted.get("document_reviews") or {}).items()
                              if isinstance(v, dict) and v.get("review_requested") is True and k in DOC_LABELS)
    return {"id": row["id"], "vendor_name": row["vendor_name"], "created_at": row["created_at"],
            "status_word": word, "status_line": status_line(dict(row)), "asks": needed,
            "asked_fields": about["fields"], "asked_documents": about["documents"], "country": country,
            "review_requested_documents": asked_review, "tracking": tracking.progress(dict(row)),
            "messages": [dict(m) for m in messages]}


@router.post("/runs/{run_id}/resubmit", status_code=201)
async def resubmit(run_id: str, request: Request, user: dict = Depends(auth.require_vendor)):
    row = _own_row(run_id, user)
    # A superseded run is the vendor's own, so it is a 409 ("already corrected"), not a 404.
    if row["superseded_by"] or status_word(dict(row)) != NEEDS_YOU:
        raise HTTPException(409, "There is nothing to correct right now.")
    _check_not_flooding(user)
    parent = dict(db.conn().execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
    parent["submission"] = db.loads(parent["submission"])
    return {"run_id": await intake.correction(request, parent, actor=user["email"])}


# ------------------------------------------------------------------ drafts

class DraftIn(BaseModel):
    data: object
    base_updated_at: str | None = None


@router.get("/draft")
def get_draft(response: Response, user: dict = Depends(auth.require_vendor)):
    """The vendor's saved form. Always 200: with no draft, `data` and `updated_at` are null (walkthrough 11:
    "no draft" is a normal answer, not a failing request). `server_time` (also in X-Server-Time) is what the page
    sends back as `base_updated_at` on its first save when there was no draft, so a late save after a send can be
    told apart (see drafts.save)."""
    now = db.now()
    response.headers["X-Server-Time"] = now
    found = drafts.load(user["id"])
    return {"data": None, "updated_at": None, **(found or {}), "server_time": now}


@router.get("/draft-saved")
def draft_saved(user: dict = Depends(auth.require_vendor)):
    """When the vendor's saved form was last saved, or null: for the submissions page's "Continue your form"
    card, without the form values."""
    found = drafts.load(user["id"])
    return {"updated_at": found["updated_at"] if found else None}


@router.put("/draft")
def put_draft(body: DraftIn, user: dict = Depends(auth.require_vendor)):
    return {"updated_at": drafts.save(user["id"], body.data, body.base_updated_at)}


@router.delete("/draft", status_code=204)
def delete_draft(user: dict = Depends(auth.require_vendor)):
    drafts.delete(user["id"])
    return Response(status_code=204)


# ------------------------------------------------------------------ bank-detail changes

@router.post("/bank-changes", status_code=201)
async def request_bank_change(request: Request, user: dict = Depends(auth.require_vendor)):
    """New bank fields (`bank`, JSON) and a bank letter (`bank_letter`, PDF) for the account's approved vendor
    record. The answer is always "Received": what the checks found shows later, and never why."""
    form = await request.form()
    bank = bank_changes.parse_bank(intake.json_field(form, "bank"))
    letter = await intake.read_pdf(form, "bank_letter")
    if letter is None:
        raise HTTPException(422, "Please attach a letter from your bank (PDF).")
    try:
        made = await run_in_threadpool(bank_changes.create, user, bank, letter)
    except bank_changes.ERRORS as error:
        raise bank_changes.http_error(error)
    return {"id": made["id"], "status_word": bank_changes.RECEIVED}


@router.get("/bank-record")
def bank_record(user: dict = Depends(auth.require_vendor)):
    """Whether this account has an approved vendor record, and the country its bank fields follow. It names no
    bank detail. Always 200, so the portal's home page makes no failing request for a vendor with no approved
    record (it then hides "Change bank details")."""
    vendor = bank_changes.approved_vendor(user["id"])
    if vendor is None:
        return {"approved": False}
    return {"approved": True, "legal_name": vendor["legal_name"], "country": bank_changes.vendor_country(vendor)}


@router.get("/notices")
def notices(user: dict = Depends(auth.require_vendor)):
    """Documents on this account's own approved record that expire within 30 days (or already have): the kind,
    the date and the days left. Nothing about anyone else, and no reasons."""
    vendor = bank_changes.approved_vendor(user["id"])
    return reminders.notices(vendor["id"]) if vendor else []


@router.get("/bank-changes")
def list_bank_changes(user: dict = Depends(auth.require_vendor)):
    return bank_changes.own(user)


@router.get("/bank-changes/{change_id}")
def get_bank_change(change_id: str, user: dict = Depends(auth.require_vendor)):
    try:
        return bank_changes.own(user, change_id)
    except bank_changes.ERRORS as error:
        raise bank_changes.http_error(error)


# ------------------------------------------------------------------ live document check (ADR-0008)

CHECKS_PER_HOUR = 30
CHECKS_AT_ONCE_PER_USER = 2
CHECKS_AT_ONCE = 2           # per process: OCR is CPU-heavy, so a few vendors can't take the whole server
SLOT_WAIT_SECONDS = 10
CHECK_LIMIT = "You have checked a lot of files in the last hour. You can still send your form; we check every file then."
CHECK_BUSY = "We're busy right now. You can still send your form; we check every file then."
_check_calls: dict[int, deque] = {}   # in memory, per process, like Pip's limits
_check_running: dict[int, int] = {}
_check_lock = threading.Lock()
_check_slots = threading.BoundedSemaphore(CHECKS_AT_ONCE)


def _start_check(user_id: int) -> None:
    """Count this check against the user's hour and in-flight limits, or 429."""
    now = auth._now().timestamp()
    with _check_lock:
        calls = _check_calls.setdefault(user_id, deque())
        while calls and calls[0] <= now - 3600:
            calls.popleft()
        if len(calls) >= CHECKS_PER_HOUR:
            raise HTTPException(429, CHECK_LIMIT)
        if _check_running.get(user_id, 0) >= CHECKS_AT_ONCE_PER_USER:
            raise HTTPException(429, CHECK_BUSY)
        calls.append(now)
        _check_running[user_id] = _check_running.get(user_id, 0) + 1
        if len(_check_calls) > 10_000:  # forget accounts that have been quiet for an hour
            for key in [k for k, v in _check_calls.items() if not v or v[-1] <= now - 3600]:
                del _check_calls[key]


def _end_check(user_id: int) -> None:
    with _check_lock:
        left = _check_running.get(user_id, 1) - 1
        if left > 0:
            _check_running[user_id] = left
        else:
            _check_running.pop(user_id, None)


def reset_check_limits() -> None:
    """For tests: forget every count."""
    with _check_lock:
        _check_calls.clear()
        _check_running.clear()


async def _take_slot() -> None:
    """A free check slot, waiting at most SLOT_WAIT_SECONDS, else 429. It waits on the event loop, not in a worker
    thread: a check that is only queuing must not hold one of the threads every other route shares."""
    deadline = time.monotonic() + SLOT_WAIT_SECONDS
    while not _check_slots.acquire(blocking=False):
        if time.monotonic() >= deadline:
            raise HTTPException(429, CHECK_BUSY)
        await asyncio.sleep(0.05)


async def _check_file(content: bytes, doc_type: str, request: Request, country: str = countries.DEFAULT) -> dict:
    """Write the bytes to a private temp folder, check them in a child process, and delete the folder, whatever
    happens. A vendor who goes away (a closed tab, a replaced file) stops the child at once."""
    folder = tempfile.mkdtemp(prefix="vo-check-")  # mode 700; the name we give the file is ours, not the vendor's
    try:
        path = Path(folder) / "document.pdf"
        path.write_bytes(content)
        return await doccheck.run_isolated(path, doc_type, gone=request.is_disconnected, country=country)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


@router.post("/documents/check")
async def check_document(request: Request, user: dict = Depends(auth.require_vendor)):
    """A quick, advisory look at one file (`file`) for one document slot (`doc_type`): ok, needs_attention or
    could_not_read, with reasons from a fixed vendor-safe list. Nothing is stored and no run is made; the full
    checks run again when the form is sent."""
    _start_check(user["id"])
    form, slot = None, False
    try:
        # A slot first, then the body: a check that is only queuing holds no file in memory.
        await _take_slot()
        slot = True
        form = await request.form()
        doc_type = form.get("doc_type")
        country = form.get("country") or countries.DEFAULT  # the form's country: its document names and slots
        if not isinstance(country, str) or country not in countries.CODES:
            raise HTTPException(422, "Choose the country your company is registered in.")
        if not isinstance(doc_type, str) or doc_type not in countries.doc_types(country):
            raise HTTPException(422, "Choose which document this is.")
        try:
            found = await intake.read_pdf(form, "file")
        except HTTPException as error:
            if error.status_code == 413:
                return doccheck.answer(doccheck.COULD_NOT_READ, ["too_big"])
            if error.status_code == 422:
                return doccheck.answer(doccheck.COULD_NOT_READ, ["wrong_format"])
            raise
        if found is None:
            raise HTTPException(422, "Choose a file to check.")
        return await _check_file(found[1], doc_type, request, country)
    finally:
        if form is not None:
            await form.close()  # deletes the copy Starlette spooled to disk for a large upload
        if slot:
            _check_slots.release()
        _end_check(user["id"])


# ------------------------------------------------------------------ IFSC auto-fill (ADR-0010)

IFSC_PER_HOUR = 120          # type-ahead, debounced: generous, but one account can't use the directory as an oracle
IFSC_AT_ONCE_PER_USER = 2
IFSC_NOT_FOUND = "We couldn't find this IFSC code. Check it and try again."
IFSC_UNKNOWN = "We couldn't check this IFSC code just now. You can type your bank name instead."
IFSC_BAD = "An IFSC code is 11 characters, like SFHB0001234."
IFSC_LIMIT = "You have looked up a lot of IFSC codes in the last hour. You can type your bank name instead."
_ifsc_calls: dict[int, deque] = {}
_ifsc_running: dict[int, int] = {}
_ifsc_lock = threading.Lock()


def _start_ifsc(user_id: int) -> None:
    now = auth._now().timestamp()
    with _ifsc_lock:
        calls = _ifsc_calls.setdefault(user_id, deque())
        while calls and calls[0] <= now - 3600:
            calls.popleft()
        if len(calls) >= IFSC_PER_HOUR or _ifsc_running.get(user_id, 0) >= IFSC_AT_ONCE_PER_USER:
            raise HTTPException(429, IFSC_LIMIT)
        calls.append(now)
        _ifsc_running[user_id] = _ifsc_running.get(user_id, 0) + 1
        if len(_ifsc_calls) > 10_000:
            for key in [k for k, v in _ifsc_calls.items() if not v or v[-1] <= now - 3600]:
                del _ifsc_calls[key]


def _end_ifsc(user_id: int) -> None:
    with _ifsc_lock:
        left = _ifsc_running.get(user_id, 1) - 1
        if left > 0:
            _ifsc_running[user_id] = left
        else:
            _ifsc_running.pop(user_id, None)


def reset_ifsc_limits() -> None:
    """For tests: forget every count."""
    with _ifsc_lock:
        _ifsc_calls.clear()
        _ifsc_running.clear()


def ifsc_answer(user_id: int, code: str) -> dict:
    """The bank of one IFSC code, for the form to fill in: {status: found, bank, branch, city, state}, or
    {status: not_found | unknown, message}. The code goes into the directory's URL, so it must be exactly the IFSC
    form (4 letters, 0, 6 letters or digits, ASCII) before anything else happens: no trimming, no other character.
    Only bank, branch, city and state go back; never the service's reason for an unknown answer."""
    value = (code or "").upper()
    if not value.isascii() or not ids.IFSC_PATTERN.fullmatch(value):
        raise HTTPException(422, IFSC_BAD)
    _start_ifsc(user_id)
    try:
        verdict = verify.lookup("ifsc", value)
    except Exception:  # a verifier must never break the form
        verdict = verify.Verdict("ifsc", value, "unknown")
    finally:
        _end_ifsc(user_id)
    if verdict.outcome == "not_found":
        return {"status": "not_found", "message": IFSC_NOT_FOUND}
    from app.verify.ifsc import bank_and_branch
    bank, branch = bank_and_branch(verdict) if verdict.outcome == "confirmed" else (None, None)
    if not bank:
        return {"status": "unknown", "message": IFSC_UNKNOWN}
    detail = verdict.detail or {}
    text = lambda v: v.strip() if isinstance(v, str) and v.strip() else None  # noqa: E731
    return {"status": "found", "bank": bank, "branch": branch, "city": text(detail.get("city")),
            "state": text(detail.get("state"))}


@router.get("/ifsc/{code}")
def ifsc(code: str, user: dict = Depends(auth.require_vendor)):
    """The bank and branch of an IFSC code, so the vendor doesn't type the bank name."""
    return ifsc_answer(user["id"], code)
