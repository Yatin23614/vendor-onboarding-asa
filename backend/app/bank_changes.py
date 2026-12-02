"""Bank-detail change requests: a payment-fraud control.

An approved vendor asks to be paid into a new account (new bank fields plus a bank letter). The request is
checked under the onboarding rules (checks.check_bank_change) and then needs two different staff members:
the first approves after phoning the vendor on the number we already hold, a second confirms, and only then
do the new details replace the old ones on the vendor record. Until `applied`, payments use the old details.

Statuses: blocked | needs_vendor | awaiting_first | awaiting_second | applied | rejected. "Open" means
needs_vendor, awaiting_first or awaiting_second (blocked is closed at once). Every move is a conditional
UPDATE (`WHERE id = ? AND status = ?`) inside one transaction with its audit line and email, so of two clicks
at the same moment only one can win; the loser gets 409.

The vendor sees five words and never a reason. Emails go to the contact address on the approved run (the
real owner hears about the change, whoever asked for it), never to anything in the request. Staff lists
show account numbers and IBANs masked to their last 4 characters.
"""

import re
import uuid

from fastapi import HTTPException
from pydantic import ValidationError

from app import auth, db, decide, extract, files, pipeline, registry, site
from app import checks as rules
from app.schema import Bank

RECEIVED, CHECKING, NEEDS_YOU, CHANGED, NOT_CHANGED = (
    "Received", "Being checked", "We need something from you", "Changed", "Not changed")
WORDS = {"blocked": NOT_CHANGED, "rejected": NOT_CHANGED, "needs_vendor": NEEDS_YOU,
         "awaiting_first": CHECKING, "awaiting_second": CHECKING, "applied": CHANGED}
OPEN = ("needs_vendor", "awaiting_first", "awaiting_second")
WAITING_ON_STAFF = ("awaiting_first", "awaiting_second")
REPLACED = "Replaced by a newer request from the vendor"
# The only rows whose `request` text a vendor may read (Ruling BF): the bank fields' format and the bank letter.
# Never the holder, sanctions, registry or shared-account rows, whatever they say.
VENDOR_REQUEST_ROWS = ("required_fields", "bank_format:", "bank_letter_date", "doc_type:bank_letter",
                       "scan_quality:bank_letter")
FALLBACK_REQUEST = "Please check your bank details and your bank letter, then send the request again."
MAX_PER_DAY = 3
MAX_FIELD_CHARS = 100
IN_PROGRESS = "You already have a change in progress."
TOO_MANY = "You have asked for 3 bank changes today. Please try again tomorrow."
NOT_FOUND = "Not found"
SELF_CONFIRM = "You approved this; another person must confirm it."
NOT_WAITING = "This request is no longer waiting for confirmation."
NOW_SHARED = "This bank account is now on file for another vendor, so the change can't be applied."
NOT_ACTIVE = "This vendor record is no longer active, so the change can't be applied."
OUTSIDE_INDIA_STAFF = ("This vendor is registered outside India, so its bank can no longer be changed here "
                       "(ADR-0009). Reject the request; the old bank stays in use.")


def _refuse_outside_india(vendor: dict) -> None:
    """A request made for a UK, German or US vendor before ADR-0009 can't be approved or applied (review M2):
    old records cannot change. Rejecting stays open, because it never moves money."""
    if (vendor.get("country") or "IN") != "IN":
        raise Conflict(OUTSIDE_INDIA_STAFF)


def outside_india() -> str:
    """For a vendor record made before the app became India-only (ADR-0009): its bank can't change online."""
    return (f"Bank details can be changed here only for vendors registered in India. Please contact "
            f"{site.procurement_contact()} to change yours.")


class NotFound(Exception):
    pass


class Conflict(Exception):
    def __init__(self, message: str = "This request has already moved on. Reload to see where it stands."):
        super().__init__(message)
        self.message = message


class TooMany(Exception):
    pass


def status_word(status: str) -> str:
    return WORDS.get(status, CHECKING)


def rejection_line() -> str:
    return f"Contact {site.procurement_contact()} if you have questions."


# ------------------------------------------------------------------ the vendor's own record

def approved_vendor(user_id: int) -> dict | None:
    """The vendor record this account owns: made from a run it submitted (corrections keep the owner) that was
    approved. An account should own at most one; if it owns several, the newest is used."""
    row = db.conn().execute(
        "SELECT v.id, v.legal_name, v.country, v.bank_key, v.bank, v.run_id, r.submission FROM vendors v "
        "JOIN runs r ON r.id = v.run_id WHERE r.owner_user_id = ? AND r.status = 'approved' AND v.status = 'active' "
        "ORDER BY v.onboarded_at DESC, v.id DESC LIMIT 1", (user_id,)).fetchone()
    if row is None:
        return None
    out = dict(row)
    out["submission"] = db.loads(out["submission"]) or {}
    return out


def vendor_bank(vendor: dict) -> dict:
    """The bank fields in use: vendors.bank once a change was applied, else (records made before that column,
    or never changed) the bank on the approved run's submission."""
    if vendor.get("bank"):
        return db.loads(vendor["bank"])
    sub = vendor.get("submission")
    if sub is None and vendor.get("run_id"):
        row = db.conn().execute("SELECT submission FROM runs WHERE id = ?", (vendor["run_id"],)).fetchone()
        sub = db.loads(row["submission"]) if row else None
    return dict((sub or {}).get("bank") or {})


def _contact(sub: dict) -> tuple[str | None, str]:
    contact = sub.get("contact") or {}
    email = contact.get("email")
    return (email if email and "@" in email else None), (contact.get("name") or "there")


# ------------------------------------------------------------------ a new request

def parse_bank(data: dict) -> dict:
    """The new bank fields, as the onboarding form takes them. 422 for anything else."""
    try:
        bank = Bank.model_validate(data).model_dump()
    except ValidationError as error:
        from app import intake

        raise HTTPException(422, intake.safe_errors(error.errors(include_url=False, include_input=False,
                                                                 include_context=False)))
    if any(isinstance(v, str) and len(v) > MAX_FIELD_CHARS for v in bank.values()):
        raise HTTPException(422, "Some bank details are too long.")
    return {k: v.strip() if isinstance(v, str) else v for k, v in bank.items() if v not in (None, "")}


def _midnight() -> str:
    return auth._stamp(auth._now().replace(hour=0, minute=0, second=0, microsecond=0))


def _check_limits(c, user_id: int, vendor_id: str) -> None:
    """A request waiting on staff blocks a new one. A `needs_vendor` request does not: the new request replaces
    it (Ruling BF). Every request sent today counts towards the daily limit, replaced ones included."""
    placeholders = ", ".join("?" for _ in WAITING_ON_STAFF)
    busy = c.execute(f"SELECT COUNT(*) FROM bank_changes WHERE vendor_id = ? AND status IN ({placeholders})",
                     (vendor_id, *WAITING_ON_STAFF)).fetchone()[0]
    if busy:
        raise Conflict(IN_PROGRESS)
    today = c.execute("SELECT COUNT(*) FROM bank_changes WHERE owner_user_id = ? AND created_at >= ?",
                      (user_id, _midnight())).fetchone()[0]
    if today >= MAX_PER_DAY:
        raise TooMany()


def _run_checks(vendor: dict, bank: dict, filename: str, key: str) -> list[dict]:
    """The onboarding rules on the new details. The letter is read like any onboarding document (local readers
    first, the LLM last), against the approved submission with the new bank laid over it."""
    sub = {**vendor["submission"], "bank": bank}
    reading = extract.extract(files.local_path(key), "bank_letter", sub=sub, today=rules.today())
    ctx = rules.Ctx(sub=sub, docs={"bank_letter": {"id": None, "filename": filename, "extraction": reading}},
                    conn=db.conn())
    items = rules.check_documents(ctx)
    verdicts = pipeline.fetch_verdicts({"bank": bank})  # the IFSC only
    items += rules.check_bank_change(bank, ctx.fields("bank_letter"), verdicts, sub=vendor["submission"],
                                     conn=db.conn())
    return items


def _status_from(items: list[dict]) -> str:
    decision = decide.decide(items)
    if decision["status"] == "rejected":
        return "blocked"
    if decision["pending_kind"] == "vendor_action":
        return "needs_vendor"
    return "awaiting_first"


ONE_OPEN_INDEX = "bank_changes_one_open"


def _is_one_open_violation(error: Exception) -> bool:
    """Only the "one open request per vendor record" index; any other integrity error is a real fault."""
    import sqlite3

    if isinstance(error, sqlite3.IntegrityError):
        # SQLite names a column index by its columns; vendor_id is unique only through this index.
        text = str(error)
        return "UNIQUE constraint failed" in text and (ONE_OPEN_INDEX in text or "bank_changes.vendor_id" in text)
    try:
        import psycopg
    except ImportError:
        return False
    return (isinstance(error, psycopg.errors.UniqueViolation)
            and getattr(error.diag, "constraint_name", None) == ONE_OPEN_INDEX)


def create(user: dict, bank: dict, letter: tuple[str, bytes]) -> dict:
    """A new request from a vendor account. Raises NotFound, Conflict or TooMany."""
    vendor = approved_vendor(user["id"])
    if vendor is None:
        raise NotFound()
    if (vendor.get("country") or "IN") != "IN":
        raise Conflict(outside_india())
    _check_limits(db.conn(), user["id"], vendor["id"])  # early, before any file is stored or read

    filename, content = letter
    change_id = "BC-" + uuid.uuid4().hex[:8].upper()
    new_keys: list[str] = []
    held: list[str] = []
    try:
        key = pipeline._put_upload(content, new_keys, held)
        items = _run_checks(vendor, bank, filename, key)
        status = _status_from(items)
        email, name = _contact(vendor["submission"])
        try:
            with db.transaction() as t:
                if isinstance(t, db.PgConnection):  # one request per account at a time decides the limits
                    t.raw.execute("SELECT pg_advisory_xact_lock(7703, %s)", (int(user["id"]),))
                _check_limits(t, user["id"], vendor["id"])
                # The vendor's own request that waits on them is replaced by this one (Ruling BF), before the
                # insert, so the one-open index sees a single open request.
                for old in t.execute("SELECT id FROM bank_changes WHERE vendor_id = ? AND status = 'needs_vendor'",
                                     (vendor["id"],)).fetchall():
                    replaced = t.execute("UPDATE bank_changes SET status = 'rejected', reject_note = ? "
                                         "WHERE id = ? AND status = 'needs_vendor'", (REPLACED, old["id"])).rowcount
                    if replaced == 1:
                        db.audit(old["id"], "bank_change_replaced", actor=user["email"], by=change_id,
                                 note=REPLACED)
                t.execute("INSERT INTO bank_changes (id, vendor_id, owner_user_id, bank, document_key, checks, status, "
                          "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                          (change_id, vendor["id"], user["id"], db.dumps(bank), key, db.dumps(items), status,
                           db.now()))
                db.audit(change_id, "bank_change_requested", actor=user["email"], vendor_id=vendor["id"],
                         status=status, checks=[f"{i['id']}={i['result']}" for i in items])
                if email:
                    _queue_email(t, change_id, email, "We received a request to change your bank details",
                                 f"Hi {name},\n\nSomeone using the vendor account for {vendor['legal_name']} "
                                 f"({vendor['id']}) asked us to change the bank account we pay into (request "
                                 f"{change_id}).\n\nWe will keep paying into the account we already hold until our "
                                 "team has checked the change, including a phone call to the number we already "
                                 "have for you.\n\nIf you did not ask for this, contact "
                                 f"{site.procurement_contact()} straight away.\n\nProcurement team")
        except Exception as error:
            if _is_one_open_violation(error):  # another request for this vendor was opened at the same moment
                raise Conflict(IN_PROGRESS) from error
            raise
    except BaseException:
        candidates = [*held, *new_keys]
        pipeline._release_uploads(held)  # our own hold first, or the cleanup would see this request as in flight
        pipeline._remove_unreferenced(candidates)
        raise
    finally:
        pipeline._release_uploads(held)
    return {"id": change_id, "status": status}


def _queue_email(t, change_id: str, to: str, subject: str, body: str) -> None:
    t.execute("INSERT INTO outbox (run_id, at, to_addr, subject, body) VALUES (?,?,?,?,?)",
              (change_id, db.now(), to, subject, body))
    db.audit(change_id, "vendor_notified", to=to, subject=subject)


# ------------------------------------------------------------------ staff actions

def _row(change_id: str) -> dict:
    row = db.conn().execute("SELECT * FROM bank_changes WHERE id = ?", (change_id,)).fetchone()
    if row is None:
        raise NotFound()
    return dict(row)


def _vendor_for(row: dict) -> dict:
    vendor = db.conn().execute("SELECT * FROM vendors WHERE id = ?", (row["vendor_id"],)).fetchone()
    vendor = dict(vendor) if vendor else {"id": row["vendor_id"], "legal_name": row["vendor_id"], "run_id": None}
    sub_row = db.conn().execute("SELECT submission FROM runs WHERE id = ?", (vendor["run_id"],)).fetchone() \
        if vendor.get("run_id") else None
    vendor["submission"] = db.loads(sub_row["submission"]) if sub_row else {}
    return vendor


def on_file(vendor: dict) -> dict:
    """The contact on the vendor's APPROVED run: the number the first approver calls. Never anything from the
    request, which whoever asked could have filled in."""
    contact = (vendor.get("submission") or {}).get("contact") or {}
    phone = contact.get("phone")
    # Only a real phone number counts as on file (H1 review I3): "n/a" or " " on an older record means the
    # approver must enter the number they called and where it came from.
    phone = phone.strip() if isinstance(phone, str) and rules.phone_ok(phone) else None
    return {"contact_name": contact.get("name") or None, "contact_phone": phone,
            "contact_email": contact.get("email") or None, "run_id": vendor.get("run_id")}


NO_PHONE = ("There is no phone number on file for this vendor. Enter the number you called and where it came "
            "from, or reject the request.")


def approve(change_id: str, user: dict, note: str, called_number: str | None = None,
            number_source: str | None = None) -> dict:
    """The first approver: they phoned the vendor on the number we already hold (the route insists on it).
    With no number on file, they must say which number they called and where it came from (Ruling BO). Either
    way the number goes into the audit line, so the trail shows which number was called and why we trusted it."""
    vendor = _vendor_for(_row(change_id))
    _refuse_outside_india(vendor)
    phone = on_file(vendor)["contact_phone"]
    if phone:
        called, source = phone, "on_file"  # a number sent as well is ignored: the run's number is the one
    elif called_number and number_source:
        called, source = called_number, number_source
    else:
        raise Conflict(NO_PHONE)
    with db.transaction() as t:
        moved = t.execute("UPDATE bank_changes SET status = 'awaiting_second', first_by = ?, first_at = ?, "
                          "called_vendor = 1, note = ? WHERE id = ? AND status = 'awaiting_first'",
                          (user["id"], db.now(), note, change_id)).rowcount
        if moved != 1:
            raise Conflict()
        db.audit(change_id, "bank_change_approved", actor=user["email"], called_vendor=True, note=note,
                 phone_on_file=phone, called_number=called, number_source=source)
    return _row(change_id)


def confirm(change_id: str, user: dict) -> dict:
    """The second approver, never the first: the new details replace the old ones on the vendor record."""
    row = _row(change_id)
    vendor = _vendor_for(row)
    _refuse_outside_india(vendor)
    bank = db.loads(row["bank"])
    key = registry.bank_key(bank, vendor.get("country")) or ""
    email, name = _contact(vendor["submission"])
    with db.transaction() as t:
        # Re-checked here, not only at request time (Ruling BH): the record may have closed, or another vendor
        # may have been given this account since. Either refuses and leaves the request awaiting_second.
        current = t.execute("SELECT status, legal_name FROM vendors WHERE id = ?", (row["vendor_id"],)).fetchone()
        if current is None or current["status"] != "active":
            raise Conflict(NOT_ACTIVE)
        if rules.bank_shared_with_another_vendor(t, bank, vendor.get("country"), current["legal_name"]):
            raise Conflict(NOW_SHARED)
        moved = t.execute("UPDATE bank_changes SET status = 'applied', second_by = ?, second_at = ? "
                          "WHERE id = ? AND status = 'awaiting_second' AND first_by <> ?",
                          (user["id"], db.now(), change_id, user["id"])).rowcount
        if moved != 1:
            now = t.execute("SELECT status FROM bank_changes WHERE id = ?", (change_id,)).fetchone()
            if now is not None and now["status"] == "awaiting_second" and row["first_by"] == user["id"]:
                raise Conflict(SELF_CONFIRM)
            raise Conflict(NOT_WAITING)
        t.execute("UPDATE vendors SET bank = ?, bank_key = ? WHERE id = ?", (row["bank"], key, row["vendor_id"]))
        db.audit(change_id, "bank_change_applied", actor=user["email"], vendor_id=row["vendor_id"],
                 first_by=row["first_by"])
        if email:
            _queue_email(t, change_id, email, "Your bank details were changed",
                         f"Hi {name},\n\nFrom today we pay {vendor['legal_name']} ({row['vendor_id']}) into the new "
                         f"bank account you asked for (request {change_id}).\n\nIf you did not ask for this, contact "
                         f"{site.procurement_contact()} straight away.\n\nProcurement team")
    return _row(change_id)


def reject(change_id: str, user: dict, note: str) -> dict:
    """Either approver (or any reviewer) can stop an open request. Stopping never moves money, so the first
    approver may do it too. The note stays with staff: the vendor is told only "Not changed"."""
    row = _row(change_id)
    if row["status"] not in OPEN:
        raise Conflict()
    vendor = _vendor_for(row)
    email, name = _contact(vendor["submission"])
    with db.transaction() as t:
        moved = t.execute("UPDATE bank_changes SET status = 'rejected', rejected_by = ?, reject_note = ? "
                          "WHERE id = ? AND status = ?", (user["id"], note, change_id, row["status"])).rowcount
        if moved != 1:
            raise Conflict()
        db.audit(change_id, "bank_change_rejected", actor=user["email"], was=row["status"], note=note)
        if email:
            _queue_email(t, change_id, email, "Your bank details were not changed",
                         f"Hi {name},\n\nWe have not changed the bank account we pay {vendor['legal_name']} into "
                         f"(request {change_id}). Payments keep going to the account we already hold.\n\n"
                         f"{rejection_line()}\n\nProcurement team")
    return _row(change_id)


# ------------------------------------------------------------------ what each side sees

def vendor_requests(items: list[dict]) -> list[str]:
    """What a vendor is asked to fix on a `needs_vendor` request (Ruling BF): the `request` text of the failed
    fixable rows about the bank fields' format and the bank letter, once per group. Every other row stays with
    staff, and any line that would use one of Pip's banned words is dropped as a last guard."""
    from app.pet.guard import BANNED

    out, seen = [], set()
    for item in items or []:
        if item.get("result") != "failed" or item.get("severity") != "fixable" or not item.get("request"):
            continue
        if not item["id"].startswith(VENDOR_REQUEST_ROWS) or BANNED.search(item["request"]):
            continue
        group = item.get("group") or item["id"]
        if group not in seen:
            seen.add(group)
            out.append(item["request"])
    return out or [FALLBACK_REQUEST]


def vendor_view(row: dict, detail: bool = False) -> dict:
    out = {"id": row["id"], "status_word": status_word(row["status"]), "created_at": row["created_at"]}
    if row["status"] == "needs_vendor":
        # A fix request may quote the account number the vendor typed ("Please check your Account number (...)").
        # The vendor never gets a full account number back, not even their own: it is masked to its last 4.
        out["requests"] = mask_text(vendor_requests(db.loads(row["checks"])), secrets_of(db.loads(row.get("bank"))))
    if detail:
        out["status_line"] = rejection_line() if out["status_word"] == NOT_CHANGED else None
    return out


def own(user: dict, change_id: str | None = None):
    """The account's own requests (newest first), or one of them. Anyone else's id is NotFound."""
    if change_id is None:
        rows = db.conn().execute("SELECT id, status, created_at, checks, bank FROM bank_changes WHERE owner_user_id = ? "
                                 "ORDER BY created_at DESC, id DESC", (user["id"],)).fetchall()
        return [vendor_view(dict(r)) for r in rows]
    row = db.conn().execute("SELECT id, status, created_at, checks, bank FROM bank_changes WHERE id = ? AND owner_user_id = ?",
                            (change_id, user["id"])).fetchone()
    if row is None:
        raise NotFound()
    return vendor_view(dict(row), detail=True)


_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){10,30}\b", re.I)
_LONG_NUMBER = re.compile(r"\b\d(?: ?\d){5,}\b")  # 6+ digits: account numbers (not dates, sort codes or IFSCs)


def mask(value: str | None) -> str | None:
    if not value:
        return value
    clean = re.sub(r"[\s-]", "", value)
    return "•••• " + clean[-4:]


def secrets_of(*banks: dict) -> list[str]:
    """The exact spellings of each bank's account number and IBAN to mask (as given, without spaces or dashes,
    and an IBAN in groups of 4), longest first so a longer spelling is replaced before a part of it."""
    found = set()
    for bank in banks:
        for key in ("account_number", "iban"):
            value = (bank or {}).get(key)
            if not value:
                continue
            clean = re.sub(r"[\s-]", "", value)
            found.update({value.strip(), clean, " ".join(clean[i:i + 4] for i in range(0, len(clean), 4))})
    return sorted((f for f in found if f), key=len, reverse=True)


# Keys whose values are phone numbers or postcodes, never bank accounts: `mask_text` leaves them alone, so the
# second approver can see which number was called (H1 review M2) and a viewer can read a postcode. An exact
# account-number spelling inside them is still masked.
NOT_ACCOUNTS = frozenset({"phone", "called_number", "phone_on_file", "contact_phone", "postal_code"})


def mask_text(value, secrets: list[str] = (), _key: str | None = None):
    """Every account number or IBAN inside a value (checks' reasons and evidence), down to its last 4: first
    each exact `secrets` spelling, whatever its length (Ruling BI), then anything shaped like one (except under
    the NOT_ACCOUNTS keys, which hold phone numbers and postcodes)."""
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, mask(secret))
        if _key in NOT_ACCOUNTS:
            return value
        value = _IBAN.sub(lambda m: mask(m.group(0)), value)
        return _LONG_NUMBER.sub(lambda m: mask(m.group(0)), value)
    if isinstance(value, list):
        return [mask_text(v, secrets, _key) for v in value]
    if isinstance(value, dict):
        return {k: mask_text(v, secrets, k) for k, v in value.items()}
    return value


def bank_values(value) -> list[dict]:
    """Every {account_number, iban} found anywhere inside a value (a submission, a run's readings), so each
    exact spelling can be masked, also inside keys that `mask_text` otherwise leaves alone."""
    found = []
    if isinstance(value, dict):
        picked = {k: value[k] for k in ("account_number", "iban") if isinstance(value.get(k), str)}
        if picked:
            found.append(picked)
        for v in value.values():
            found += bank_values(v)
    elif isinstance(value, list):
        for v in value:
            found += bank_values(v)
    return found


def masked_bank(bank: dict) -> dict:
    return {k: (mask(v) if k in ("account_number", "iban") else v) for k, v in (bank or {}).items()}


def _names(ids: set) -> dict:
    ids = {i for i in ids if i is not None}
    if not ids:
        return {}
    marks = ", ".join("?" for _ in ids)
    rows = db.conn().execute(f"SELECT id, name, email FROM users WHERE id IN ({marks})", tuple(ids)).fetchall()
    return {r["id"]: {"name": r["name"], "email": r["email"]} for r in rows}


def staff_view(row: dict, people: dict, history: list | None = None) -> dict:
    vendor = _vendor_for(row)
    secrets = secrets_of(db.loads(row["bank"]), vendor_bank(vendor))
    out = {"id": row["id"], "vendor_id": row["vendor_id"], "legal_name": vendor.get("legal_name"),
           "status": row["status"], "status_word": status_word(row["status"]), "created_at": row["created_at"],
           "bank": masked_bank(db.loads(row["bank"])),
           "old_bank": masked_bank(vendor_bank(vendor)) if row["status"] != "applied" else None,
           "checks": mask_text(db.loads(row["checks"]) or [], secrets), "has_letter": bool(row["document_key"]),
           "called_vendor": bool(row["called_vendor"]), "note": mask_text(row["note"], secrets),
           "reject_note": mask_text(row["reject_note"], secrets),
           "first_by": row["first_by"], "first_at": row["first_at"], "second_by": row["second_by"],
           "second_at": row["second_at"], "rejected_by": row["rejected_by"], **on_file(vendor)}
    for field in ("first_by", "second_by", "rejected_by"):
        out[f"{field}_name"] = (people.get(row[field]) or {}).get("name") if row[field] is not None else None
    if history is not None:
        out["history"] = [{**h, "detail": mask_text(h["detail"], secrets)} for h in history]
    return out


def latest_applied() -> dict[str, dict]:
    """Each vendor's newest applied bank change: vendor_id -> {id, second_at}. One query for the whole list."""
    out: dict[str, dict] = {}
    for r in db.conn().execute("SELECT vendor_id, id, second_at FROM bank_changes WHERE status = 'applied' "
                               "ORDER BY second_at, id").fetchall():
        out[r["vendor_id"]] = {"id": r["id"], "second_at": r["second_at"]}  # later rows are newer
    return out


def current_bank(vendor: dict, latest: dict | None) -> dict:
    """For the vendor list: the bank in use, masked to the last 4, and the newest applied change (id and date).
    `vendor` carries its approved run's `submission` (JSON) when it has one."""
    sub = vendor.get("submission")
    bank = vendor_bank({"bank": vendor.get("bank"), "submission": db.loads(sub) if isinstance(sub, str) else sub or {}})
    return {"current_bank": masked_bank(bank), "bank_change_id": latest["id"] if latest else None,
            "bank_changed_at": latest["second_at"] if latest else None}


def queue(status: str | None = None, limit: int = 200) -> list[dict]:
    where, params = ("WHERE status = ?", [status]) if status else ("", [])
    rows = [dict(r) for r in db.conn().execute(
        f"SELECT * FROM bank_changes {where} ORDER BY created_at DESC, id DESC LIMIT ?",
        (*params, min(max(limit, 1), 500))).fetchall()]
    people = _names({r[f] for r in rows for f in ("first_by", "second_by", "rejected_by")})
    return [staff_view(r, people) for r in rows]


def staff_detail(change_id: str) -> dict:
    row = _row(change_id)
    people = _names({row["first_by"], row["second_by"], row["rejected_by"]})
    history = [{"at": h["at"], "actor": h["actor"], "action": h["action"], "detail": db.loads(h["detail"])}
               for h in db.conn().execute("SELECT at, actor, action, detail FROM audit WHERE run_id = ? ORDER BY id",
                                          (change_id,)).fetchall()]
    return staff_view(row, people, history)


def letter(change_id: str) -> bytes:
    row = _row(change_id)
    data = files.get(row["document_key"]) if row["document_key"] else None
    if data is None:
        raise NotFound()
    return data


ERRORS = (NotFound, Conflict, TooMany)


def http_error(error: Exception) -> HTTPException:
    """One of ERRORS as the answer the routes give."""
    if isinstance(error, NotFound):
        return HTTPException(404, NOT_FOUND)
    if isinstance(error, Conflict):
        return HTTPException(409, error.message)
    return HTTPException(429, TOO_MANY)
