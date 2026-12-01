"""Reminders before an approved vendor's documents expire, and the daily clean-up of stale data.

Two things expire for an approved vendor: the liability insurance (`expiry_date` on the certificate) and the
bank letter, which goes stale 365 days after its `letter_date`. The dates come from what was read off the
approved run's documents; a bank letter sent with an applied bank change replaces the onboarding one.

One email per (vendor, kind, threshold), with thresholds of 30 days, 7 days and the day itself. A job that
missed some days sends only the most urgent threshold it has now reached, never a burst. The `reminders` table
(primary key vendor_id, kind, threshold, due_on: a renewed document has a new date, so a new cycle) is
written in the same transaction as the email, and `ON CONFLICT DO NOTHING` decides who queued it, so two runs on the same day, or at the same moment, send one email.

The email says which document, the date, where to sign in and who to contact. It never says why.

`run` also does the retention clean-up (Ruling BE): verifier answers older than 90 days and drafts untouched for
30 days (drafts can hold bank details) are deleted.
"""

import datetime

from app import db, site
from app import checks as rules

THRESHOLDS = (30, 7, 0)
LETTER_VALID_DAYS = 365
VERIFICATION_KEEP_DAYS = 90
DRAFT_KEEP_DAYS = 30
DOCUMENTS = {"insurance": "insurance certificate", "bank_letter": "bank letter"}


class Result(int):
    """What `run` returns: the number of emails queued (so it compares like that number), plus what was purged."""

    def __new__(cls, queued: int, purged_verifications: int = 0, purged_drafts: int = 0):
        self = super().__new__(cls, queued)
        self.purged_verifications = purged_verifications
        self.purged_drafts = purged_drafts
        return self

    @property
    def queued(self) -> int:
        return int(self)

    def as_dict(self) -> dict:
        return {"queued": int(self), "purged_verifications": self.purged_verifications,
                "purged_drafts": self.purged_drafts}


# ------------------------------------------------------------------ where the dates come from

def _approved_vendors(vendor_id: str | None = None) -> list[dict]:
    """Active vendor records made from an approved run (the vendor master rows have no run, so no documents)."""
    sql = ("SELECT v.id, v.legal_name, v.run_id, r.submission, r.owner_user_id FROM vendors v "
           "JOIN runs r ON r.id = v.run_id "
           "WHERE v.status = 'active' AND r.status = 'approved'")
    args: tuple = ()
    if vendor_id:
        sql, args = sql + " AND v.id = ?", (vendor_id,)
    return [dict(r) for r in db.conn().execute(sql + " ORDER BY v.id", args).fetchall()]


def _approved_run_fields(run_id: str, doc_type: str) -> dict:
    """The fields read off one document of the approved run, like `Ctx.fields`: nothing if the reader found the
    document was another type. They are in the run's finished `documents` stage."""
    row = db.conn().execute("SELECT data FROM events WHERE run_id = ? AND stage = 'documents' AND state = 'done' "
                            "ORDER BY id DESC LIMIT 1", (run_id,)).fetchone()
    if row is None:
        return {}
    for extraction in (db.loads(row[0]) or {}).get("extractions", []):  # row[0]: a Postgres row is dict-like too
        if extraction.get("type") == doc_type and extraction.get("detected_type") == doc_type:
            return extraction.get("fields") or {}
    return {}


def _latest_applied_letter_date(vendor_id: str) -> datetime.date | None:
    """The date on the bank letter that came with the newest applied bank change. It is the date the letter check
    passed with (stored in the request's check rows); if that row has no date (a future-dated letter goes to
    review), the day the change was applied stands in, since staff had a current letter in front of them then."""
    row = db.conn().execute("SELECT checks, second_at FROM bank_changes WHERE vendor_id = ? AND status = 'applied' "
                            "ORDER BY second_at DESC, id DESC LIMIT 1", (vendor_id,)).fetchone()
    if row is None:
        return None
    for item in db.loads(row["checks"]) or []:
        if item.get("id") == "bank_letter_date" and item.get("result") == "passed":
            found = rules._date((item.get("evidence") or {}).get("date"))
            if found:
                return found
    return rules._date((row["second_at"] or "")[:10])


OPEN_BANK_CHANGE = ("needs_vendor", "awaiting_first", "awaiting_second")  # bank_changes.OPEN (no import cycle)


def _with_open_bank_change() -> set[str]:
    """Vendors with a bank-change request still open: their new letter is on its way, so no letter reminder."""
    marks = ", ".join("?" for _ in OPEN_BANK_CHANGE)
    return {r[0] for r in db.conn().execute(
        f"SELECT DISTINCT vendor_id FROM bank_changes WHERE status IN ({marks})", OPEN_BANK_CHANGE).fetchall()}


def renew_by(vendor: dict, kind: str) -> str:
    """How the vendor sends the new document: "bank_change" (the portal page) only for a bank letter on a record
    that a vendor account owns; anything else, or a record staff added (no account), is "email"."""
    return "bank_change" if kind == "bank_letter" and vendor.get("owner_user_id") is not None else "email"


def _expiries(vendor_id: str | None = None):
    """Every (vendor, kind, due date) there is, whether near or not. No bank letter while a change is open."""
    paused = _with_open_bank_change()
    for vendor in _approved_vendors(vendor_id):
        expiry = rules._date(_approved_run_fields(vendor["run_id"], "insurance_certificate").get("expiry_date"))
        letter = _latest_applied_letter_date(vendor["id"]) or rules._date(
            _approved_run_fields(vendor["run_id"], "bank_letter").get("letter_date"))
        for kind, due_on in (("insurance", expiry),
                             ("bank_letter", letter + datetime.timedelta(days=LETTER_VALID_DAYS) if letter else None)):
            if due_on and not (kind == "bank_letter" and vendor["id"] in paused):
                yield vendor, kind, due_on


def _threshold(days_left: int) -> int | None:
    """The most urgent threshold reached (smallest that is at least the days left), or None if none yet."""
    reached = [t for t in THRESHOLDS if days_left <= t]
    return min(reached) if reached else None


def due(today: datetime.date | None = None, vendor_id: str | None = None) -> list[dict]:
    """Documents that reached a threshold by `today`: {vendor_id, kind, due_on, threshold} (plus legal_name,
    days_left, which staff and the portal show). Not yet queued ones and queued ones alike."""
    today = today or rules.today()
    out = []
    for vendor, kind, due_on in _expiries(vendor_id):
        days_left = (due_on - today).days
        threshold = _threshold(days_left)
        if threshold is not None:
            out.append({"vendor_id": vendor["id"], "kind": kind, "due_on": due_on.isoformat(), "threshold": threshold,
                        "legal_name": vendor["legal_name"], "days_left": days_left,
                        "renew": renew_by(vendor, kind)})
    return sorted(out, key=lambda i: (i["days_left"], i["vendor_id"], i["kind"]))


def upcoming(today: datetime.date | None = None) -> list[dict]:
    """What staff see: soonest first, overdue ones at the top."""
    return [{k: i[k] for k in ("vendor_id", "legal_name", "kind", "due_on", "days_left", "threshold", "renew")}
            for i in due(today)]


def notices(vendor_id: str, today: datetime.date | None = None) -> list[dict]:
    """What a vendor sees about their own record: the document, when, how many days are left and how to renew
    ("bank_change": the portal page; "email": send it to the procurement contact)."""
    return [{"kind": i["kind"], "due_on": i["due_on"], "days_left": i["days_left"], "renew": i["renew"]}
            for i in due(today, vendor_id)]


# ------------------------------------------------------------------ the email

def _email(vendor: dict, item: dict) -> tuple[str, str]:
    document = DOCUMENTS[item["kind"]]
    date, left = item["due_on"], item["days_left"]
    if item["kind"] == "insurance":
        when = ("expires today" if left == 0 else f"expires on {date}" if left > 0 else f"expired on {date}")
        subject = f"Your insurance certificate {when}"
        line = f"Your insurance certificate {when}."
    else:
        when = ("is a year old today" if left == 0 else f"will be a year old on {date}" if left > 0
                else f"is more than a year old (it turned a year old on {date})")
        subject = f"Your bank letter {when}" if left > 0 else "Your bank letter is a year old"
        line = f"Your bank letter {when}. We need one from the last 12 months."
    contact = (vendor["submission"] or {}).get("contact") or {}
    name = contact.get("name") or "there"
    if item["kind"] == "insurance":
        # There is no renewal form for the insurance certificate yet: the vendor sends it by email.
        how = f"Please send us the new certificate: reply to this email or write to {site.procurement_contact()}."
    elif item.get("renew") != "bank_change":
        # Staff added this vendor, so no vendor account can open the bank-change page: email it, like insurance.
        how = f"Please send us the new bank letter: reply to this email or write to {site.procurement_contact()}."
    else:
        how = (f"Send a new bank letter here: {site.public_url()}/portal/bank-change\n\n"
               f"If you have questions, contact {site.procurement_contact()}.")
    body = (f"Hi {name},\n\n{line} Please send us a new {document} for {vendor['legal_name']} "
            f"({vendor['vendor_id']}).\n\n{how}\n\nProcurement team")
    return subject, body


def _queue_email(t, run_id: str, to: str, subject: str, body: str) -> None:
    t.execute("INSERT INTO outbox (run_id, at, to_addr, subject, body) VALUES (?,?,?,?,?)",
              (run_id, db.now(), to, subject, body))


# ------------------------------------------------------------------ the job

def _queue(vendor: dict, item: dict) -> bool:
    """Record the reminder and queue its email together. False if this one was already queued."""
    contact = (vendor["submission"] or {}).get("contact") or {}
    email = contact.get("email")
    subject, body = _email({**vendor, "vendor_id": item["vendor_id"]}, item)
    with db.transaction() as t:
        # The primary key decides who queues it: of two runs at the same moment only one inserts a row, and the
        # other leaves with nothing written. Any other database error is a real fault and stops the run.
        claimed = t.execute("INSERT INTO reminders (vendor_id, kind, threshold, due_on, queued_at) VALUES (?,?,?,?,?) "
                            "ON CONFLICT (vendor_id, kind, threshold, due_on) DO NOTHING",
                            (item["vendor_id"], item["kind"], item["threshold"], item["due_on"], db.now())).rowcount
        if claimed != 1:
            return False
        if not (email and "@" in email):
            return False  # kept on record so it isn't retried every day, but there is nobody to write to
        _queue_email(t, vendor["run_id"], email, subject, body)
        db.audit(vendor["run_id"], "reminder_queued", vendor_id=item["vendor_id"], kind=item["kind"],
                 threshold=item["threshold"], due_on=item["due_on"], to=email)
        return True


def _cutoff(days: int) -> str:
    gone = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    return gone.isoformat(timespec="milliseconds")  # the shape db.now() writes, so strings compare in order


def purge() -> tuple[int, int]:
    """Delete verifier answers older than 90 days and drafts untouched for 30. By the wall clock, not VO_TODAY:
    it is about how long data has been kept."""
    with db.transaction() as t:
        verifications = t.execute("DELETE FROM verifications WHERE checked_at < ?",
                                  (_cutoff(VERIFICATION_KEEP_DAYS),)).rowcount
        stale_drafts = t.execute("DELETE FROM drafts WHERE updated_at < ?", (_cutoff(DRAFT_KEEP_DAYS),)).rowcount
        if verifications or stale_drafts:
            db.audit(None, "retention_purge", verifications=verifications, drafts=stale_drafts)
    return verifications, stale_drafts


def run(today: datetime.date | None = None) -> Result:
    """Queue every reminder that is due and not yet queued, then purge. Safe to run any number of times a day."""
    today = today or rules.today()
    vendors = {v["id"]: v for v in _approved_vendors()}
    queued = 0
    for item in due(today):
        vendor = vendors.get(item["vendor_id"])
        if vendor is None:
            continue
        vendor = {**vendor, "submission": db.loads(vendor["submission"]) or {}}
        if _queue(vendor, item):
            queued += 1
    verifications, stale_drafts = purge()
    return Result(queued, verifications, stale_drafts)
