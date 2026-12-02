"""A vendor's half-filled company form, kept on the server so they can come back to it.

One draft per vendor account. It holds form values only, never files, and never more than 32 KB. It is
deleted when the vendor sends the form (in the same transaction as the run), and after 30 days."""

import datetime

from fastapi import HTTPException
from pydantic import ValidationError

from app import db
from app.schema import Submission

MAX_BYTES = 32 * 1024
KEEP_DAYS = 30
TOO_LARGE = "This draft is too large."
ALREADY_SENT = "This draft was already sent."


def _cutoff() -> str:
    gone = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=KEEP_DAYS)
    return gone.isoformat(timespec="milliseconds")


def load(user_id: int) -> dict | None:
    """The vendor's draft, or None. A draft older than 30 days is deleted here and reads as none."""
    row = db.conn().execute("SELECT data, updated_at FROM drafts WHERE user_id = ?", (user_id,)).fetchone()
    if row is None:
        return None
    if row["updated_at"] < _cutoff():
        delete(user_id)
        return None
    return {"data": db.loads(row["data"]), "updated_at": row["updated_at"]}


def clean(data) -> dict:
    """The form values as the submission shape reads them, with nothing the vendor shouldn't keep here:
    every field optional, no documents, and a 422 that never repeats what was typed."""
    from app import intake  # here, not at the top: intake imports pipeline, and pipeline imports this module

    if not isinstance(data, dict):
        raise HTTPException(422, "The draft must be an object.")
    if len(db.dumps(data).encode()) > MAX_BYTES:
        raise HTTPException(413, TOO_LARGE)
    try:
        # No documents, and no review requests: they belong to files, which drafts never hold.
        kept = {k: v for k, v in data.items() if k not in ("documents", "document_reviews")}
        return Submission.model_validate(kept).model_dump(exclude={"documents", "document_reviews"})
    except ValidationError as error:
        raise HTTPException(422, intake.safe_errors(error.errors(include_url=False, include_input=False,
                                                                 include_context=False)))


def save(user_id: int, data: dict, base_updated_at: str | None) -> str:
    """Store the draft and return its new timestamp.

    With no draft row, the form was sent (or the draft deleted) since the client last looked. If the vendor
    has a run newer than `base_updated_at` (the draft time the client last saw, or the server time when it
    found none), this save is a late one from another tab, and it must not bring the draft back: 409."""
    values = clean(data)
    stamp = db.now()
    with db.transaction() as t:
        had = t.execute("SELECT 1 FROM drafts WHERE user_id = ?", (user_id,)).fetchone() is not None
        t.execute("INSERT INTO drafts (user_id, data, updated_at) VALUES (?, ?, ?) "
                  "ON CONFLICT (user_id) DO UPDATE SET data = excluded.data, updated_at = excluded.updated_at",
                  (user_id, db.dumps(values), stamp))
        if not had and base_updated_at is not None:
            # Checked after the write, so a send that commits at the same moment still wins (the 409 rolls back).
            newer = t.execute("SELECT COUNT(*) FROM runs WHERE owner_user_id = ? AND parent_id IS NULL "
                              "AND created_at > ?", (user_id, base_updated_at)).fetchone()[0]
            if newer:
                raise HTTPException(409, ALREADY_SENT)
    return stamp


def delete(user_id: int, t=None) -> None:
    (t or db.conn()).execute("DELETE FROM drafts WHERE user_id = ?", (user_id,))
