"""The vendor portal: a vendor submits and follows their own submissions, and nothing else.

A vendor sees a run only if they made it through this portal (runs.owner_user_id). Any other run id,
including a staff run, answers 404 "Not found", never 403, so ids can't be probed. Answers hold five plain
status words and the emails already sent to the vendor: no checks, scores, stages or reasons."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app import auth, bank_changes, db, drafts, intake, reminders, site
from app.pet.guard import BANNED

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


# What a generic ask names when a check's own request could reveal an internal check (BANNED words). The key is
# the start of the check id; the first match wins.
_ASK_FIELDS = (("doc_present:", "the documents you sent"), ("doc_type:", "the documents you sent"),
               ("scan_quality:", "the documents you sent"), ("bank", "your bank details"),
               ("tax", "your tax ID"), ("pan", "your PAN"), ("gst", "your GSTIN and address"),
               ("company", "your company details"), ("lei", "your company details"),
               ("email", "your contact details"), ("phone", "your contact details"),
               ("insurance", "your insurance certificate"))


def _ask_text(check: dict) -> str:
    text = check.get("request") or ""
    if text and not BANNED.search(text):
        return text
    field = next((label for start, label in _ASK_FIELDS if check["id"].startswith(start)), "the details you sent")
    return f"Please check {field}."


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
    needed = []
    if word == NEEDS_YOU:
        result = db.conn().execute("SELECT result FROM runs WHERE id = ?", (run_id,)).fetchone()[0]
        needed = asks(db.loads(result) if result else None)
    return {"id": row["id"], "vendor_name": row["vendor_name"], "created_at": row["created_at"],
            "status_word": word, "status_line": status_line(dict(row)), "asks": needed,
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
def get_draft(user: dict = Depends(auth.require_vendor)):
    """The vendor's saved form, or 404. The 404 carries the server's time, which the page sends back as
    `base_updated_at` on its first save so a late save after a send can be told apart (see drafts.save)."""
    found = drafts.load(user["id"])
    if found is None:
        raise HTTPException(404, "No draft", headers={"X-Server-Time": db.now()})
    return found


@router.get("/draft-saved")
def draft_saved(user: dict = Depends(auth.require_vendor)):
    """When the vendor's saved form was last saved, or null: for the submissions page's "Continue your form"
    card. Always 200 (unlike GET /draft), so a vendor with no draft makes no failing request there."""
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
    """Whether this account has an approved vendor record, and the country the bank fields follow. It names no
    bank detail. Always 200, so the portal's home page makes no failing request for a vendor with no approved
    record (it then hides "Change bank details")."""
    vendor = bank_changes.approved_vendor(user["id"])
    if vendor is None:
        return {"approved": False}
    return {"approved": True, "legal_name": vendor["legal_name"], "country": vendor["country"]}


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
