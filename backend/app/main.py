import asyncio
import contextlib
import datetime
import json
import logging
import os
import re
import urllib.parse
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from pydantic import BaseModel, Field, StrictBool, StringConstraints, ValidationError, field_validator
from starlette.datastructures import UploadFile

from app import auth, auth_api, bank_changes, db, extract, files, intake, llm, pipeline, portal, reminders, risk, run_rows, samples, scan, timing, verify
from app import checks as rules
from app.pet.api import pet_router
from app.security import SecurityHeaders
from app.upload_guard import UploadGuard
from app.ml import cards, drift, shadow
from app.schema import DOC_LABELS, Submission

log = logging.getLogger(__name__)


@contextlib.asynccontextmanager
async def lifespan(_app):
    auth.seed_demo_users()  # does nothing unless VO_DEMO_USERS=1
    auth.seed_admin_from_env()  # does nothing unless VO_ADMIN_EMAIL and VO_ADMIN_PASSWORD are set
    auth.warn_about_demo_accounts()  # outside demo mode, demo accounts can't sign in
    warn_about_verifiers()
    yield


def warn_about_verifiers() -> None:
    """An unknown VO_VERIFIERS value is read as "choose" (see verify.mode); say so once at start-up."""
    value = os.environ.get("VO_VERIFIERS", "").strip()
    if value and value.lower() not in ("off", "live", "fake"):
        log.warning("VO_VERIFIERS is '%s', which is not off, live or fake, so it is ignored and the mode is chosen "
                    "from VO_LLM and VO_DEMO_USERS (now: %s).", value, verify.mode())


def _demo_only() -> None:
    """Sample runs carry made-up identifiers and skip the outside checks, so a live site must never take them."""
    if not auth.demo_mode():
        raise HTTPException(404, "Not found")


def _refuse_sample_chain(run_id: str) -> None:
    """Outside demo mode, a run that goes back to a built-in sample cannot be resubmitted by staff (404)."""
    if auth.demo_mode():
        return
    c = db.conn()
    row = c.execute("SELECT id, source, parent_id FROM runs WHERE id = ?", (run_id,)).fetchone()
    if row is not None and pipeline.is_sample_run(c, row):
        raise HTTPException(404, "Not found")


# No published API docs: they would list every route to anyone (tests read app.openapi() directly).
app = FastAPI(title="Vendor onboarding", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(RequestValidationError)
async def _validation_error(_request: Request, error: RequestValidationError) -> JSONResponse:
    """FastAPI's 422 body, without what the person sent: each error keeps only loc, msg and type.
    (The default carries `input`, so a too-long password would be echoed back and end up in logs and proxies.)"""
    return JSONResponse({"detail": intake.safe_errors(error.errors())}, status_code=422)


@app.exception_handler(pipeline.AlreadyCorrected)
async def _already_corrected(_request: Request, _error: pipeline.AlreadyCorrected) -> JSONResponse:
    return JSONResponse({"detail": "There is nothing to correct right now."}, status_code=409)


app.include_router(auth_api.router)
app.include_router(auth_api.users_router)
app.include_router(portal.router)
app.include_router(pet_router)


# Compress responses over 1 KB: the interface's JavaScript goes from 259 KB to 82 KB, which halved a
# phone's first load on 4G (2.2 s to 1.2 s). The live run stream (text/event-stream) is left alone by
# GZipMiddleware, so its events are never held back.
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(UploadGuard)  # refuses oversized forms before any of the body is read
app.add_middleware(SecurityHeaders)  # outermost: also covers gzip's and error responses


def _run_row(row) -> dict:
    out = dict(row)
    out["submission"] = db.loads(out["submission"])
    out["result"] = db.loads(out["result"])
    return out


def _get_run(run_id: str) -> dict:
    row = db.conn().execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "No such run")
    return _run_row(row)


_merge = pipeline.merge


_read_files = intake.read_files
_submission = intake.submission


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/samples", dependencies=[Depends(auth.require_role("viewer"))])
def list_samples():
    _demo_only()  # a live site has no samples, so it does not list them either (H1 review M3)
    return samples.list_samples()


@app.post("/api/runs/sample/{name}")
def run_sample(name: str, user: dict = Depends(auth.require_role("reviewer"))):
    _demo_only()
    try:
        data, files = samples.load(name)
    except LookupError:
        raise HTTPException(404, "No such sample")
    return {"run_id": pipeline.create_run(_submission(data), files, source=f"sample:{name}", actor=user["email"])}


@app.post("/api/runs")
async def create_run(request: Request, user: dict = Depends(auth.require_role("reviewer"))):
    return {"run_id": await intake.new_run(request, actor=user["email"])}


@app.post("/api/runs/{run_id}/resubmit")
async def resubmit(run_id: str, request: Request, user: dict = Depends(auth.require_role("reviewer"))):
    parent = _get_run(run_id)
    _refuse_sample_chain(run_id)
    if parent["status"] != "pending" or parent["superseded_by"]:
        raise HTTPException(409, "Only the latest pending run can be resubmitted")
    return {"run_id": await intake.correction(request, parent, actor=user["email"])}


@app.post("/api/runs/{run_id}/resubmit-sample")
def resubmit_sample(run_id: str, user: dict = Depends(auth.require_role("reviewer"))):
    """Demo helper: send the corrections a sample vendor would send."""
    _demo_only()
    parent = _get_run(run_id)
    root = _history(parent)[0]
    source = db.conn().execute("SELECT source FROM runs WHERE id = ?", (root["id"],)).fetchone()[0] or ""
    name = source.removeprefix("sample:") if source.startswith("sample:") else None
    loaded = samples.load_patch(name) if name else None
    if loaded is None:
        raise HTTPException(404, "This run has no prepared resubmission")
    if parent["status"] != "pending" or parent["superseded_by"]:
        raise HTTPException(409, "Only the latest pending run can be resubmitted")
    # A run stored for a sample whose folder now holds a vendor of another country (an old UK run of sample 03,
    # which is Indian since ADR-0009): its prepared corrections are for the other country, so a plain 409.
    sample_country = ((samples.load(name)[0].get("company") or {}).get("country")) or "IN"
    if ((parent["submission"].get("company") or {}).get("country") or "IN") != sample_country:
        raise HTTPException(409, "This sample's prepared corrections are for a vendor in another country.")
    patch, files = loaded
    merged = _merge(parent["submission"], patch)
    return {"run_id": pipeline.create_run(_submission(merged), files, source="resubmission", parent=parent,
                                       actor=user["email"])}


SAMPLE_NOT_APPROVED = "This is a built-in sample vendor. Sample runs can only be approved in demo mode."


class ReviewIn(BaseModel):
    action: Literal["approve", "reject"]
    note: str = Field(min_length=3, max_length=1000)


@app.post("/api/runs/{run_id}/review")
def review(run_id: str, body: ReviewIn, user: dict = Depends(auth.require_role("reviewer"))):
    if body.action == "approve" and not auth.demo_mode():
        c = db.conn()
        row = c.execute("SELECT id, source, parent_id FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is not None and pipeline.is_sample_run(c, row):
            # Made-up identifiers that never went through the outside checks (H1 review M4).
            raise HTTPException(409, SAMPLE_NOT_APPROVED)
    try:
        pipeline.review(run_id, body.action, user, body.note)
    except LookupError:
        raise HTTPException(404, "No such run")
    except ValueError as error:
        raise HTTPException(409, str(error))
    return _get_run(run_id)


def _sees_bank(user: dict) -> bool:
    """Full account numbers and bank letters are for reviewers and admins. A viewer sees the last 4 only, the
    same masking as the vendor list and the bank-change pages (security M2)."""
    return user["role"] in auth.ROLES and auth.ROLES.index(user["role"]) >= auth.ROLES.index("reviewer")


def _mask_for(user: dict, value, secrets: list[str] = ()):
    return value if _sees_bank(user) else bank_changes.mask_text(value, secrets)


@app.get("/api/runs")
def list_runs(status: str | None = None, limit: int = 200, user: dict = Depends(auth.require_role("viewer"))):
    rows = run_rows.run_rows("status = ?" if status else "", [status] if status else [], limit=max(1, min(limit, 500)))
    return rows if _sees_bank(user) else [{**r, "headline": _mask_for(user, r["headline"])} for r in rows]


@app.get("/api/stats", dependencies=[Depends(auth.require_role("viewer"))])
def stats():
    c = db.conn()
    rows = c.execute("SELECT status, pending_kind, COUNT(*) n FROM runs WHERE superseded_by IS NULL "
                     "GROUP BY status, pending_kind").fetchall()
    by = {"approved": 0, "rejected": 0, "pending_vendor": 0, "pending_review": 0, "running": 0, "error": 0}
    for r in rows:
        key = r["status"] if r["status"] != "pending" else (
            "pending_vendor" if r["pending_kind"] == "vendor_action" else "pending_review")
        by[key] = by.get(key, 0) + r["n"]
    avg = c.execute("SELECT AVG(json_extract(result, '$.duration_ms')) FROM runs WHERE result IS NOT NULL").fetchone()[0]
    checks = c.execute("SELECT result FROM runs WHERE result IS NOT NULL").fetchall()
    reasons: dict[str, int] = {}
    for row in checks:
        for check in json.loads(row[0])["checks"]:
            if check["result"] in ("failed", "review"):
                reasons[check["title"]] = reasons.get(check["title"], 0) + 1
    top = sorted(reasons.items(), key=lambda kv: -kv[1])[:6]
    return {"by_status": by, "total": sum(by.values()), "avg_duration_ms": int(avg or 0),
            "top_issues": [{"title": t, "count": n} for t, n in top],
            "vendors": c.execute("SELECT COUNT(*) FROM vendors").fetchone()[0]}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str, user: dict = Depends(auth.require_role("viewer"))):
    run = _get_run(run_id)
    c = db.conn()
    run["events"] = [dict(r, data=db.loads(r["data"])) for r in
                     c.execute("SELECT * FROM events WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()]
    run["audit"] = [dict(r, detail=db.loads(r["detail"])) for r in
                    c.execute("SELECT * FROM audit WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()]
    run["outbox"] = [dict(r) for r in c.execute("SELECT * FROM outbox WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()]
    run["stages"] = [{"id": s, "label": label} for s, label in pipeline.STAGES]
    run["history"] = _history(run)
    run["follow_up"] = timing.follow_up(run["created_at"], run["pending_kind"]) if run["status"] == "pending" else None
    # Who changed the bank or contact details in a correction (security H1), and who may not approve this run
    # alone: those people and the staff member who sent it (final review I2). `review` refuses the same list.
    run["guarded_changes_by"] = pipeline.staff_guarded_changes(run_id)
    run["cannot_approve"] = pipeline.cannot_approve(run_id)
    if not _sees_bank(user):
        bank = (run["submission"] or {}).get("bank") or {}
        secrets = bank_changes.secrets_of(*bank_changes.bank_values([run["submission"], run["result"], run["events"]]))
        run["submission"] = {**run["submission"], "bank": bank_changes.masked_bank(bank)}
        for key in ("result", "events", "audit", "outbox"):
            run[key] = bank_changes.mask_text(run[key], secrets)
    return run


def _history(run: dict) -> list[dict]:
    """Every attempt for this vendor, oldest first."""
    c = db.conn()
    first = run
    while first["parent_id"]:
        first = _run_row(c.execute("SELECT * FROM runs WHERE id = ?", (first["parent_id"],)).fetchone())
    chain, current = [], first
    while current:
        chain.append({"id": current["id"], "attempt": current["attempt"], "status": current["status"],
                      "pending_kind": current["pending_kind"], "created_at": current["created_at"]})
        nxt = current["superseded_by"]
        current = _run_row(c.execute("SELECT * FROM runs WHERE id = ?", (nxt,)).fetchone()) if nxt else None
    return chain


@app.get("/api/runs/{run_id}/events")
async def stream_events(run_id: str, after: int = 0, user: dict = Depends(auth.require_role("viewer"))):
    # The same exact values as get_run (final review M2): the submission, the result and the events so far, and
    # each new event's own values below, so a short account number on a letter is masked too.
    run = _get_run(run_id)
    known = bank_changes.bank_values([run["submission"], run["result"], [db.loads(r[0]) for r in db.conn().execute(
        "SELECT data FROM events WHERE run_id = ?", (run_id,)).fetchall()]])

    async def gen():
        nonlocal known
        last = after
        idle = 0
        listener = await asyncio.to_thread(db.Listener, "run_events")
        try:
            while idle < 600:
                rows = db.conn().execute("SELECT * FROM events WHERE run_id = ? AND id > ? ORDER BY id",
                                         (run_id, last)).fetchall()
                for r in rows:
                    last = r["id"]
                    event = dict(r, data=db.loads(r["data"]))
                    known = known + bank_changes.bank_values(event["data"])
                    payload = _mask_for(user, event, bank_changes.secrets_of(*known))
                    yield f"id: {r['id']}\ndata: {json.dumps(payload, default=str)}\n\n"
                    if r["stage"] in ("complete", "error"):
                        return
                idle = 0 if rows else idle + 1
                await asyncio.to_thread(listener.wait, run_id, 0.5)
        finally:
            listener.close()

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/runs/{run_id}/recheck", dependencies=[Depends(auth.require_role("viewer"))])
def recheck(run_id: str):
    try:
        return pipeline.recheck(run_id)
    except LookupError:
        raise HTTPException(404, "No such run")
    except ValueError as error:
        raise HTTPException(409, str(error))


@app.get("/api/analytics", dependencies=[Depends(auth.require_role("viewer"))])
def analytics_summary():
    """History from the Parquet warehouse (DuckDB). Null until scripts.export_parquet has run."""
    from app import analytics

    return {"available": analytics.available(), "summary": analytics.summary()}


@app.get("/api/audit/verify", dependencies=[Depends(auth.require_role("admin"))])
def verify_audit():
    return db.verify_audit()


def content_disposition(filename: str | None, fallback: str = "document.pdf") -> str:
    """An inline Content-Disposition header for any filename (security M3). Headers are Latin-1, so a Hindi
    or Chinese name used to give a 500. RFC 6266 / 5987: a plain-ASCII `filename` (unsafe characters become
    '_') for old clients, and the real name UTF-8 percent-encoded in `filename*`."""
    name = (filename or "").replace("\r", "").replace("\n", "").strip() or fallback
    ascii_name = re.sub(r'[^A-Za-z0-9._ ()-]', "_", name).strip() or fallback
    if not ascii_name.lower().endswith(".pdf") and name.lower().endswith(".pdf"):
        ascii_name += ".pdf"
    return f"inline; filename=\"{ascii_name}\"; filename*=UTF-8''{urllib.parse.quote(name, safe='')}"


@app.get("/api/documents/{doc_id}")
def document(doc_id: str, user: dict = Depends(auth.require_role("viewer"))):
    row = db.conn().execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "No such document")
    if row["declared_type"] == "bank_letter" and not _sees_bank(user):
        # Like the bank-change letter: it shows the full account number (security M2).
        raise HTTPException(403, "Your role can't do this")
    data = files.get(row["path"]) if not Path(row["path"]).is_absolute() else Path(row["path"]).read_bytes()
    if data is None:
        raise HTTPException(404, "The document's file is missing from the file store")
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": content_disposition(row["filename"])})


@app.get("/api/ela/{name}", dependencies=[Depends(auth.require_role("reviewer"))])
def ela_picture(name: str):
    """The editing map: the scanned page itself in grey, cropped to the flagged area. On a bank letter that is
    the account number, so like the letter it is for reviewers and admins (final review I3). The picture's name
    does not say which document it came from, so the route is reviewer-only for every document."""
    if not re.fullmatch(r"[0-9a-f]{24}\.png", name):
        raise HTTPException(404, "No such picture")
    data = files.get(f"ela/{name}")
    if data is None:
        raise HTTPException(404, "No such picture")
    return Response(data, media_type="image/png")


@app.get("/api/models", dependencies=[Depends(auth.require_role("viewer"))])
def models():
    runs = [db.loads(r[0]) for r in db.conn().execute(
        "SELECT json_extract(result, '$.risk') FROM runs WHERE superseded_by IS NULL AND result IS NOT NULL").fetchall()]
    live_risk = [r for r in runs if r]
    out = []
    order = ["local_first_reading", "scan_quality", "scan_forgery", "document_authenticity", "names", risk.CARD, risk.CHALLENGER_CARD, "follow_up_timing"]
    for card in sorted(cards.all_cards(), key=lambda c: order.index(c.name) if c.name in order else len(order)):
        entry = {k: v for k, v in asdict(card).items() if k != "params"}
        entry["settings"] = {k: v for k, v in card.params.items()
                             if k in ("threshold", "unreadable_chance_limit", "bands", "vendor_action", "internal_review")}
        if card.name == scan.QUALITY_CARD:
            entry["drift"] = scan.drift_report(card.params, _live_scans(), scan.unreadable_limit())
        if card.name == risk.CARD:
            entry["shadow"] = shadow.summary(risk.CARD)
            entry["drift"] = _risk_drift(card, live_risk)
        out.append(entry)
    return out


@app.get("/api/verifiers", dependencies=[Depends(auth.require_role("admin"))])
def verifiers():
    """Whether the free outside checks are on, and the latest answer from each service."""
    last = verify.last_outcomes()
    return {"mode": verify.mode(),
            "services": [{"service": name, "label": rules.EXTERNAL_NAMES[name], **last[name]} for name in verify.SERVICES]}


@app.get("/api/ifsc/{code}")
def staff_ifsc(code: str, user: dict = Depends(auth.require_role("reviewer"))):
    """The staff form's IFSC auto-fill: the same answer, checks and limits as the vendor portal's route. Reviewer
    and up, like creating a run (the only form that uses it)."""
    return portal.ifsc_answer(user["id"], code)


RECENT_CALLS = 20  # health is judged on the latest calls, so an outage shows within minutes


def _quantile(values: list[int], q: float) -> int | None:
    if not values:
        return None
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))]


def _price(name: str) -> float | None:
    """Price per million tokens, from the environment. Never hard-coded: providers change prices often."""
    try:
        return float(os.environ[name])
    except (KeyError, ValueError):
        return None


@app.get("/api/llm", dependencies=[Depends(auth.require_role("viewer"))])
def llm_health(days: int = 7):
    """How the LLM reader is doing: failures, speed, tokens, cost. A failed call doesn't stop a run (the
    local reader takes over), so without this an outage would go unnoticed."""
    since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)).isoformat()
    # Document reading only: vendors' questions to Pip (purpose 'pet') have their own breaker and are counted apart.
    rows = [dict(r) for r in db.conn().execute(
        "SELECT * FROM llm_calls WHERE at >= ? AND purpose = 'extract' ORDER BY id DESC", (since,)).fetchall()]
    pet_rows = db.conn().execute(
        "SELECT outcome FROM llm_calls WHERE at >= ? AND purpose = 'pet'", (since,)).fetchall()
    ok = [r for r in rows if r["outcome"] == "ok"]
    recent = rows[:RECENT_CALLS]
    recent_failures = sum(r["outcome"] != "ok" for r in recent)
    if _breaker_state() and _breaker_state()["paused"]:
        status = "paused"
    elif not recent:
        status = "no calls yet"
    elif recent_failures / len(recent) >= 0.5:
        status = "failing"
    elif recent_failures / len(recent) >= 0.1:
        status = "degraded"
    else:
        status = "healthy"
    tokens_in = sum(r["prompt_tokens"] or 0 for r in ok)
    tokens_out = sum(r["completion_tokens"] or 0 for r in ok)
    price_in, price_out = _price("VO_LLM_PRICE_IN_PER_MTOK"), _price("VO_LLM_PRICE_OUT_PER_MTOK")
    cost = (tokens_in * price_in + tokens_out * price_out) / 1e6 if price_in is not None and price_out is not None else None
    failures = [r for r in rows if r["outcome"] != "ok"]
    durations = [r["duration_ms"] for r in ok]
    return {
        "days": days, "status": status, "calls": len(rows), "ok": len(ok),
        "failure_rate": round(len(failures) / len(rows), 3) if rows else None,
        "recent": {"calls": len(recent), "failures": recent_failures},
        "failures_by_outcome": dict(sorted(Counter(r["outcome"] for r in failures).items())),
        "last_failure": {"at": failures[0]["at"], "outcome": failures[0]["outcome"]} if failures else None,
        "retried_calls": sum(r["attempts"] > 1 for r in rows),
        "median_ms": _quantile(durations, 0.5), "p95_ms": _quantile(durations, 0.95),
        "tokens_per_call": {"in": round(tokens_in / len(ok)) if ok else None,
                            "out": round(tokens_out / len(ok)) if ok else None},
        "cost": round(cost, 4) if cost is not None else None,
        "currency": os.environ.get("VO_LLM_PRICE_CURRENCY", "USD"),
        "cost_per_call": round(cost / len(ok), 6) if cost is not None and ok else None,
        "prompt_versions": dict(Counter(r["prompt_version"] for r in rows)),
        "current_prompt_version": extract.prompt_version(),
        "breaker": _breaker_state(),
        "pet": {"calls": len(pet_rows), "ok": sum(r[0] == "ok" for r in pet_rows)},
    }


def _breaker_state() -> dict | None:
    client = llm.client_from_env()
    return llm.breaker(client.model).state() if client else None


def _live_scans() -> list[dict]:
    """The image analysis of every scanned document read in a current run (latest 1,000 runs)."""
    scans = []
    for row in db.conn().execute(
            "SELECT e.data FROM events e JOIN runs r ON r.id = e.run_id WHERE e.stage = 'documents' "
            "AND e.state = 'done' AND r.superseded_by IS NULL ORDER BY e.id DESC LIMIT 1000").fetchall():
        for extraction in (db.loads(row[0]) or {}).get("extractions", []):  # row[0]: a Postgres row is dict-like
            if extraction.get("scan"):
                scans.append(extraction["scan"])
    return scans


def _risk_drift(card, live: list[dict]) -> dict:
    shares = card.params.get("train_shares", {})
    by_group = {g: drift.psi_shares(shares.get(g, {}), [r["facts"][g] for r in live]) for g in shares}
    worst = max((v for v in by_group.values() if v is not None), default=None)
    score_psi = drift.psi(card.params.get("test_score_quantiles", []), [r["chance"] for r in live])
    value = max([v for v in (worst, score_psi) if v is not None], default=None)
    return {"rows": len(live), "psi": round(value, 3) if value is not None else None,
            "label": drift.drift_label(value, len(live)),
            "by_fact": {g: round(v, 3) for g, v in by_group.items() if v is not None}}


@app.get("/api/vendors", dependencies=[Depends(auth.require_role("viewer"))])
def vendors():
    # Neither the raw `bank` JSON nor `bank_key` (both hold the full account number or IBAN; the key stays in the
    # database for matching). The bank in use is shown masked to its last 4, with the newest applied bank change (its id and date) if there is one.
    rows = [dict(r) for r in db.conn().execute(
        "SELECT v.*, r.submission AS run_submission FROM vendors v LEFT JOIN runs r ON r.id = v.run_id "
        "ORDER BY v.onboarded_at DESC").fetchall()]
    latest = bank_changes.latest_applied()
    return [{**{k: v for k, v in r.items() if k not in ("bank", "bank_key", "run_submission")},
             **bank_changes.current_bank({"bank": r["bank"], "submission": r["run_submission"]}, latest.get(r["id"]))}
            for r in rows]


# ------------------------------------------------------------------ bank-detail changes (two people approve)

class BankApproveIn(BaseModel):
    called_vendor: StrictBool = False  # exactly true: "yes" or 1 is a 422, never a tick
    note: str = Field(default="", max_length=1000)
    # Only when no phone number is on file: the number the approver called and where it came from.
    called_number: str | None = Field(default=None, max_length=40)
    # Trimmed before the length check (H1 review M1): ten spaces are not a source.
    number_source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=200)] | None = None

    @field_validator("called_number")
    @classmethod
    def _phone_shape(cls, value):
        if value is not None and not rules.phone_ok(value):
            raise ValueError(f"Enter a phone number: {rules.PHONE_HINT}.")
        return rules.tidy_phone(value) if value else value


class BankRejectIn(BaseModel):
    note: str = Field(min_length=3, max_length=1000)


@app.get("/api/bank-changes", dependencies=[Depends(auth.require_role("viewer"))])
def bank_change_queue(status: str | None = None, limit: int = 200):
    """Every request, newest first. Account numbers and IBANs are masked to their last 4 characters."""
    return bank_changes.queue(status, limit)


@app.get("/api/bank-changes/{change_id}", dependencies=[Depends(auth.require_role("viewer"))])
def bank_change_detail(change_id: str):
    try:
        return bank_changes.staff_detail(change_id)
    except bank_changes.ERRORS as error:
        raise bank_changes.http_error(error)


@app.get("/api/bank-changes/{change_id}/letter", dependencies=[Depends(auth.require_role("reviewer"))])
def bank_change_letter(change_id: str):
    try:
        data = bank_changes.letter(change_id)
    except bank_changes.ERRORS as error:
        raise bank_changes.http_error(error)
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": content_disposition(f"{change_id}-bank-letter.pdf")})


@app.post("/api/bank-changes/{change_id}/approve")
def bank_change_approve(change_id: str, body: BankApproveIn, user: dict = Depends(auth.require_role("reviewer"))):
    if not body.called_vendor:
        raise HTTPException(422, "Call the vendor on the phone number we already hold, and tick the box once "
                                 "they have confirmed this change.")
    try:
        bank_changes.approve(change_id, user, body.note, body.called_number, body.number_source)
        return bank_changes.staff_detail(change_id)
    except bank_changes.ERRORS as error:
        raise bank_changes.http_error(error)


@app.post("/api/bank-changes/{change_id}/confirm")
def bank_change_confirm(change_id: str, user: dict = Depends(auth.require_role("reviewer"))):
    try:
        bank_changes.confirm(change_id, user)
        return bank_changes.staff_detail(change_id)
    except bank_changes.ERRORS as error:
        raise bank_changes.http_error(error)


@app.post("/api/bank-changes/{change_id}/reject")
def bank_change_reject(change_id: str, body: BankRejectIn, user: dict = Depends(auth.require_role("reviewer"))):
    try:
        bank_changes.reject(change_id, user, body.note)
        return bank_changes.staff_detail(change_id)
    except bank_changes.ERRORS as error:
        raise bank_changes.http_error(error)


# ------------------------------------------------------------------ document expiry reminders

@app.get("/api/reminders/upcoming", dependencies=[Depends(auth.require_role("viewer"))])
def reminders_upcoming():
    """Approved vendors' documents that expire within 30 days (or already have), soonest first."""
    return reminders.upcoming()


@app.post("/api/reminders/run")
def reminders_run(user: dict = Depends(auth.require_role("admin"))):
    """The daily job, on demand. Safe to repeat: a reminder already queued is never queued twice."""
    result = reminders.run().as_dict()
    db.audit(None, "reminders_run", actor=user["email"], **result)
    return result


@app.get("/api/outbox", dependencies=[Depends(auth.require_role("viewer"))])
def outbox():
    return [dict(r) for r in db.conn().execute("SELECT * FROM outbox ORDER BY id DESC LIMIT 100").fetchall()]


class BuildFiles(StaticFiles):
    """The interface's build files. Their names contain a hash of their content (index-C7pSs0W5.js), so a
    new build gets new names: browsers may keep each one for a year and never ask again."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


DIST = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", BuildFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "No such API route")
        # Always checked with the server, so a new build (with new file names) is picked up at once.
        return FileResponse(DIST / "index.html", headers={"Cache-Control": "no-cache"})
