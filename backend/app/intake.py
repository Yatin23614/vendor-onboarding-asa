"""Reading a submission form (JSON plus PDF uploads) into a Submission. Shared by the staff routes and the
vendor portal, so both accept the same fields and apply the same limits."""

import json

from fastapi import HTTPException, Request
from pydantic import ValidationError
from starlette.datastructures import UploadFile

from app import pipeline, site, upload_guard
from app.schema import DOC_LABELS, Submission

MAX_FILE_BYTES = upload_guard.MAX_FILE_BYTES
MAX_FIELD_BYTES = 64 * 1024  # the `submission` text field
TOO_LARGE = upload_guard.TOO_LARGE
CHUNK = 64 * 1024


def json_field(form, name: str) -> dict:
    """A JSON text field of a form, at most 64 KB. A missing field is an empty object."""
    raw = form.get(name) or "{}"
    if not isinstance(raw, str):
        raise HTTPException(422, f"{name} must be JSON")
    if len(raw.encode()) > MAX_FIELD_BYTES:
        raise HTTPException(413, TOO_LARGE)
    try:
        data = json.loads(raw)
    except ValueError:
        raise HTTPException(422, f"{name} must be JSON")
    if not isinstance(data, dict):
        raise HTTPException(422, f"{name} must be JSON")
    return data


async def read_pdf(form, name: str) -> tuple[str, bytes] | None:
    """The upload in field `name` as (filename, bytes), or None if none was sent. At most 10 MB, and a PDF."""
    upload = form.get(name)
    if not (isinstance(upload, UploadFile) and upload.filename):
        return None
    content = b""
    while len(content) <= MAX_FILE_BYTES:  # in chunks: stops one byte past the cap
        chunk = await upload.read(min(CHUNK, MAX_FILE_BYTES + 1 - len(content)))
        if not chunk:
            break
        content += chunk
    if len(content) > MAX_FILE_BYTES:
        raise HTTPException(413, TOO_LARGE)
    if not content.startswith(b"%PDF"):
        # Name the document slot, never the uploaded filename: that is whatever the sender typed.
        label = DOC_LABELS.get(name)
        raise HTTPException(422, f"The {label[0].lower() + label[1:]} is not a PDF." if label
                            else "One of the files is not a PDF.")
    return upload.filename, content


async def read_files(request: Request) -> tuple[dict, dict[str, tuple[str, bytes]]]:
    form = await request.form()
    data = json_field(form, "submission")
    files = {}
    for doc_type in DOC_LABELS:
        found = await read_pdf(form, doc_type)
        if found:
            files[doc_type] = found
    return data, files


def outside_india() -> str:
    return (f"This submission is for a vendor registered outside India. It can't be corrected here any more; "
            f"please contact {site.procurement_contact()}.")


def safe_errors(errors: list[dict]) -> list[dict]:
    """Validation errors without what the person sent: each keeps only loc, msg and type. (Pydantic's own
    list carries `input`, which would echo bank details or a password back into responses, logs and proxies.)"""
    return [{k: e[k] for k in ("loc", "msg", "type") if k in e} for e in errors]


def submission(data: dict) -> Submission:
    try:
        return pipeline.submission(data)
    except ValidationError as error:
        raise HTTPException(422, safe_errors(error.errors(include_url=False, include_input=False,
                                                          include_context=False)))


async def new_run(request: Request, *, actor: str, owner_user_id: int | None = None,
                  default_legal_name: str | None = None) -> str:
    """A first submission from a form. `default_legal_name` fills an empty legal name."""
    data, files = await read_files(request)
    if default_legal_name:
        company = data.get("company")
        if not isinstance(company, dict):
            company = data["company"] = {}
        if not str(company.get("legal_name") or "").strip():
            company["legal_name"] = default_legal_name
    return pipeline.create_run(submission(data), files, source="form", actor=actor, owner_user_id=owner_user_id)


def refuse_outside_india(parent: dict) -> None:
    """A run stored before the app became India-only (ADR-0009) opens, but it can't be corrected online."""
    if (((parent.get("submission") or {}).get("company") or {}).get("country") or "IN") != "IN":
        raise HTTPException(409, outside_india())


async def correction(request: Request, parent: dict, *, actor: str) -> str:
    """A correction to `parent`: the new run keeps the parent's owner (create_run copies it)."""
    patch, files = await read_files(request)
    refuse_outside_india(parent)
    base = dict(parent["submission"])
    # A review request belongs to a file: a slot with a new file drops the old request unless the patch asks again.
    reviews = base.get("document_reviews")
    if isinstance(reviews, dict):
        base["document_reviews"] = {k: v for k, v in reviews.items() if k not in files}
    merged = pipeline.merge(base, {k: v for k, v in patch.items() if k != "documents"})
    # `{"review_requested": false}` in the patch withdraws a request on a file the correction keeps.
    if isinstance(merged.get("document_reviews"), dict):
        merged["document_reviews"] = {k: v for k, v in merged["document_reviews"].items()
                                      if isinstance(v, dict) and v.get("review_requested") is True}
    return pipeline.create_run(submission(merged), files, source="resubmission", parent=parent, actor=actor)
