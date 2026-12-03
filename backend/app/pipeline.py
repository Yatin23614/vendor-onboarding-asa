"""Runs one submission through every stage and records what happened at each step.

Each stage writes a 'started' and a 'done' event; the live run view streams these. A run never
stops half-way on bad input: missing data makes later checks 'skipped', not crash.
"""

import collections
import copy
import json
import os
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor

from app import checks as rules
from app import authenticity, db, decide, drafts, extract, files, ids, registry, risk, verify
from app.schema import COUNTRY_NAMES, DOC_LABELS, Bank, Contact, Submission, tidy_phone

METHOD_WORDS = {"local_text": "read locally", "llm_text": "read by the LLM", "llm_vision": "read from a scan by the LLM",
                "rules_fallback": "read by the label reader", "ocr_tesseract": "read from a scan by OCR",
                "ocr_rapidocr": "read from a scan by OCR", "none": "unreadable"}


def merge(base: dict, patch: dict) -> dict:
    """A resubmission: the earlier submission with the vendor's changes laid over it, nested keys too."""
    out = dict(base)
    for key, value in patch.items():
        out[key] = merge(out.get(key) or {}, value) if isinstance(value, dict) else value
    return out


def submission(data: dict) -> Submission:
    """Submission data (as sent, or as stored on a run) to a checked Submission. Raises pydantic's
    ValidationError; the web layer turns that into a 422."""
    return Submission.model_validate({k: v for k, v in data.items() if k != "documents"})


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")

STAGES = [
    ("intake", "Receive submission"),
    ("completeness", "Check completeness"),
    ("documents", "Read documents"),
    ("formats", "Validate formats"),
    ("cross_check", "Cross-check fields"),
    ("risk", "Registry, sanctions & duplicates"),
    ("decision", "Decide"),
    ("notify", "Notify vendor"),
]
_executor = ThreadPoolExecutor(max_workers=4)
_vendor_lock = threading.Lock()


def stage_delay() -> float:
    return float(os.environ.get("VO_STAGE_DELAY", "0.5"))


# Files are content-addressed, so two requests with the same bytes share one key. A key a request is still
# using is counted here, and a failing request's cleanup leaves it alone. The counter is per process (the
# Dockerfile runs one uvicorn worker); several workers would need a delayed sweep instead.
# The lock guards the counter only: file-store and database calls happen outside it, except the final delete.
_in_flight: collections.Counter = collections.Counter()
_in_flight_lock = threading.Lock()


def _put_upload(content: bytes, new_keys: list[str], held: list[str] | None = None) -> str:
    """Store the bytes; a key this call made for the first time goes on `new_keys`. The key is held (counted as
    in flight, and listed on `held`) until `_release_uploads` lets it go, so cleanup cannot delete it meanwhile.
    Cleanup deletes only at count 0, under the lock, so a holder never loses its key; a request that holds it
    after a delete sees it missing and stores it again."""
    key = f"uploads/{files.sha256(content)}.pdf"
    with _in_flight_lock:
        _in_flight[key] += 1
        if held is not None:
            held.append(key)
    if not files.exists(key):
        new_keys.append(key)
    return files.put(content, "uploads", "pdf")


def _release_uploads(keys: list[str]) -> None:
    with _in_flight_lock:
        for key in keys:
            _in_flight[key] -= 1
            if _in_flight[key] <= 0:
                del _in_flight[key]
    keys.clear()


def _busy(key: str) -> bool:
    with _in_flight_lock:
        return _in_flight.get(key, 0) > 0


def _referenced(key: str) -> bool:
    """A document row or a bank-change request uses the file (both keep uploads by the same content key)."""
    c = db.conn()
    return (c.execute("SELECT COUNT(*) FROM documents WHERE path = ?", (key,)).fetchone()[0] != 0
            or c.execute("SELECT COUNT(*) FROM bank_changes WHERE document_key = ?", (key,)).fetchone()[0] != 0)


def _remove_unreferenced(keys: list[str]) -> None:
    """After a refused submission: delete the files it held, unless a document row uses them or another request
    is still storing them. Never fails the request that is already failing."""
    for key in dict.fromkeys(keys):
        try:
            if _busy(key):
                continue
            if _referenced(key):  # a cheap early skip; the answer is checked again below
                continue
            with _in_flight_lock:
                # A holder may have arrived, committed its row and let go since the checks above (the count
                # went 0, 1, 0), so the row is looked up again here. Failure paths only, so the query is short.
                if _in_flight.get(key, 0) == 0 and not _referenced(key):
                    files.delete(key)
        except Exception:
            traceback.print_exc()


def _new_run_id() -> str:
    return "R-" + uuid.uuid4().hex[:8].upper()


class AlreadyCorrected(Exception):
    """The run being corrected already has a newer run (someone corrected it first)."""


def create_run(submission: Submission, uploads: dict[str, tuple[str, bytes]], source: str,
               parent: dict | None = None, background: bool = True, actor: str | None = None,
               owner_user_id: int | None = None) -> str:
    run_id = _new_run_id()
    sub = submission.model_dump()
    docs: dict[str, str] = {}
    if parent:
        for doc_type, doc_id in (parent["submission"].get("documents") or {}).items():
            docs[doc_type] = doc_id  # unchanged documents carry over from the earlier attempt
    if owner_user_id is None and parent:
        owner_user_id = parent.get("owner_user_id")  # a correction stays with the vendor who made the run

    # The bytes go to the file store first (ADR-0003); their rows, the claim and the run commit together.
    # If anything inside fails (a lost correction race included), the rows roll back and the files this
    # call stored for the first time are deleted again, so a refused submission leaves nothing behind.
    new_keys: list[str] = []
    held: list[str] = []
    try:
        stored = {doc_type: (filename, files.sha256(content), _put_upload(content, new_keys, held))
                  for doc_type, (filename, content) in uploads.items()}
        with db.transaction() as t:
            if parent:
                # Claim the parent first: of two corrections sent at once, only one finds it still unreplaced.
                claimed = t.execute("UPDATE runs SET superseded_by = ? WHERE id = ? AND superseded_by IS NULL",
                                    (run_id, parent["id"])).rowcount
                if claimed != 1:
                    raise AlreadyCorrected(parent["id"])
            for doc_type, (filename, digest, key) in stored.items():
                doc_id = uuid.uuid4().hex[:12]
                t.execute("INSERT INTO documents (id, run_id, declared_type, filename, sha256, path) "
                          "VALUES (?,?,?,?,?,?)", (doc_id, run_id, doc_type, filename, digest, key))
                docs[doc_type] = doc_id
            sub["documents"] = docs
            t.execute(
                "INSERT INTO runs (id, created_at, status, vendor_name, country, source, parent_id, attempt, "
                "submission, owner_user_id) VALUES (?, ?, 'running', ?, ?, ?, ?, ?, ?, ?)",
                (run_id, db.now(), rules.get(sub, "company.legal_name"), rules.get(sub, "company.country"), source,
                 parent["id"] if parent else None, (parent["attempt"] + 1) if parent else 1, db.dumps(sub),
                 owner_user_id),
            )
            if owner_user_id is not None and not parent:
                drafts.delete(owner_user_id, t)  # a vendor's first send ends their saved draft, in the same commit
            extra = {"changed": changed_sections(parent["submission"], sub)} if parent else {}
            db.audit(run_id, "submission_received",
                     actor=actor or ("demo" if source.startswith("sample:") else "vendor"),
                     source=source, documents=sorted(docs), parent=parent["id"] if parent else None, **extra)
    except BaseException:
        candidates = [*held, *new_keys]  # every key this request held, not only the ones it stored first
        _release_uploads(held)  # our own hold first, or the cleanup would see this very request as in flight
        _remove_unreferenced(candidates)
        raise
    finally:
        _release_uploads(held)
    if background:
        _executor.submit(execute, run_id)
    else:
        execute(run_id)
    return run_id


def emit(run_id: str, stage: str, state: str, summary: str | None = None, data=None) -> None:
    db.conn().execute("INSERT INTO events (run_id, at, stage, state, summary, data) VALUES (?,?,?,?,?,?)",
                      (run_id, db.now(), stage, state, summary, db.dumps(data) if data is not None else None))
    db.notify("run_events", run_id)  # Postgres: wakes the live view at once


def _summary(items: list[dict]) -> str:
    counts = {}
    for item in items:
        counts[item["result"]] = counts.get(item["result"], 0) + 1
    order = ["passed", "failed", "review", "warning", "skipped"]
    return ", ".join(f"{counts[k]} {k}" for k in order if counts.get(k)) or "nothing to check"


def _load_docs(sub: dict) -> dict:
    out = {}
    for doc_type, doc_id in (sub.get("documents") or {}).items():
        row = db.conn().execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
        if row:
            out[doc_type] = {"id": row["id"], "filename": row["filename"], "path": row["path"], "sha256": row["sha256"]}
    return out


def execute(run_id: str) -> None:
    try:
        _execute(run_id)
    except Exception as error:  # the run must end in a visible state, never hang on 'running'
        emit(run_id, "error", "done", f"Process error: {error}", {"trace": traceback.format_exc()[-2000:]})
        db.conn().execute("UPDATE runs SET status='error', finished_at=? WHERE id=?", (db.now(), run_id))
        db.audit(run_id, "run_failed", error=str(error))


SAMPLE_PREFIX = "sample:"


def is_sample_run(c, row) -> bool:
    """A run of a built-in sample, or a resubmission that goes back to one. Its identifiers are made up, so
    they are never sent to outside services (the real ones would not know them and the run would stall)."""
    seen = set()
    while row is not None and row["id"] not in seen:
        if (row["source"] or "").startswith(SAMPLE_PREFIX):
            return True
        if not row["parent_id"]:
            return False
        seen.add(row["id"])
        row = c.execute("SELECT id, source, parent_id FROM runs WHERE id = ?", (row["parent_id"],)).fetchone()
    return False


def fetch_verdicts(sub: dict, *, sample: bool = False) -> list[verify.Verdict]:
    """Ask the free official services about the identifiers on the form. Only a key that passes our own
    format check is sent. A service that fails is one `unknown` answer, never an error for the run.
    For sample data nothing is sent: each service the form would use gets a placeholder answer."""
    if verify.mode() == "off":
        return []
    company = sub.get("company") or {}
    from app import countries

    country = countries.get(company.get("country"))
    services = country.verifiers if country else ()
    wanted: list[tuple[str, str]] = []
    tax_id = (sub.get("tax") or {}).get("tax_id")
    if "vies" in services and tax_id:
        value, problem = ids.validate_de_vat(tax_id)
        if not problem:
            wanted.append(("vies", ids.tax_key(value)))
    number = company.get("registration_number")
    if "companies_house" in services and number and number.strip():
        value, problem = ids.validate_uk_company_number(number)
        if not problem:
            wanted.append(("companies_house", value))
    lei = company.get("lei")
    if lei and lei.strip():
        value, problem = ids.validate_lei(lei)
        if not problem:
            wanted.append(("gleif", value))
    ifsc = (sub.get("bank") or {}).get("ifsc")
    if "ifsc" in services and ifsc and ifsc.strip():
        value, problem = ids.validate_ifsc(ifsc)
        if not problem:
            wanted.append(("ifsc", value))
    if sample:
        return [verify.Verdict(service, key, "unknown", detail={"reason": "sample data"}) for service, key in wanted]
    out = []
    for service, key in wanted:
        try:
            out.append(verify.lookup(service, key))
        except Exception:  # a verifier must never break a run
            out.append(verify.Verdict(service, key, "unknown", detail={"reason": "lookup failed"}))
    return out


def _stage(run_id, stage, fn):
    emit(run_id, stage, "started")
    time.sleep(stage_delay())
    summary, data = fn()
    emit(run_id, stage, "done", summary, data)
    return data


def _execute(run_id: str) -> None:
    c = db.conn()
    row = c.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    sub = json.loads(row["submission"])
    started = time.monotonic()
    all_checks: list[dict] = []
    docs = _load_docs(sub)
    ctx = rules.Ctx(sub=sub, docs={}, conn=c)

    def intake():
        company = sub.get("company") or {}
        country = COUNTRY_NAMES.get(company.get("country"), "no country given")
        return (f"{company.get('legal_name') or 'Unnamed vendor'}, {country}, {_plural(len(docs), 'document')}",
                {"documents":[{"type": k, "label": DOC_LABELS[k], "filename": v["filename"]}
                                                           for k, v in docs.items()]})
    _stage(run_id, "intake", intake)

    def completeness():
        items = rules.check_completeness(ctx)
        all_checks.extend(items)
        return _summary(items), {"checks": items}
    ctx.docs = {k: {"id": v["id"], "filename": v["filename"], "extraction": None} for k, v in docs.items()}
    _stage(run_id, "completeness", completeness)

    def documents():
        extractions = []
        for doc_type, doc in docs.items():
            result = extract.extract(files.local_path(doc["path"]), doc_type, sub=sub, today=ctx.today)
            ctx.docs[doc_type]["extraction"] = result
            # The file's own traces (ADR-0012): signature, editing software, reuse by another vendor, learned score.
            facts = authenticity.inspect_document(c, files.local_path(doc["path"]), run_id, doc["id"], doc["sha256"])
            ctx.docs[doc_type]["authenticity"] = facts
            extractions.append({"type": doc_type, "label": DOC_LABELS[doc_type], "filename": doc["filename"],
                                "document_id": doc["id"], **result, "authenticity": authenticity.staff_view(facts)})
        items = rules.check_documents(ctx) + rules.check_authenticity(ctx)
        all_checks.extend(items)
        counts: dict[str, int] = {}
        for e in extractions:
            counts[METHOD_WORDS[e["method"]]] = counts.get(METHOD_WORDS[e["method"]], 0) + 1
        how = "; ".join(f"{n} {words}" for words, n in counts.items()) or "no documents"
        return f"{how}. {_summary(items).capitalize()}", {"extractions": extractions, "checks": items}
    _stage(run_id, "documents", documents)

    for stage, fn in (("formats", rules.check_formats), ("cross_check", rules.check_cross)):
        def run_checks(fn=fn):
            items = fn(ctx)
            all_checks.extend(items)
            return _summary(items), {"checks": items}
        _stage(run_id, stage, run_checks)

    risk_score = None

    def risk_stage():
        nonlocal risk_score
        items = rules.check_risk(ctx)
        sample = is_sample_run(c, row)
        verdicts = fetch_verdicts(sub, sample=sample)
        items.extend(rules.check_external(ctx, verdicts, sample=sample))
        items.extend(rules.check_bank_name(ctx, verdicts, sample=sample))
        # A sample's corrections are canned (the sample vendor's), so they are not a staff member's change.
        items.extend(rules.check_staff_changes([] if sample else staff_guarded_changes(run_id)))
        risk_score = risk.score(sub, ctx.docs, run_id, ctx.today)
        if risk_score and risk_score["band"] == "high":
            items.append({"id": "risk_score", "stage": "risk", "title": "Risk score", "result": "warning",
                          "severity": "info", "group": "risk_score", "request": None, "evidence": {},
                          "reason": f"The risk model puts this vendor in the riskiest tenth ({risk_score['chance']:.0%} "
                                    f"chance a reviewer finds a problem, against {risk_score['base_rate']:.0%} on "
                                    f"average): {'; '.join(risk_score['reasons']).lower()}. It doesn't change the "
                                    "decision; it says where to look harder."})
        all_checks.extend(items)
        summary = _summary(items)
        if risk_score:
            summary += f". Risk score {risk_score['chance']:.0%} ({risk_score['band']})"
        return summary, {"checks": items, "risk": risk_score}
    _stage(run_id, "risk", risk_stage)

    decision = decide.decide(all_checks)
    vendor_id = None
    # The stages below only work out what to record. Everything is written in one transaction at the end
    # (new vendor, email, final status, audit lines), so a crash can't leave a vendor approved without
    # its audit line, or an email queued for a decision that was never saved. Holding the vendor lock
    # until then keeps the reserved vendor ID unique.
    reserved = decision["status"] == "approved" and _vendor_lock.acquire()
    try:
        def deciding():
            nonlocal vendor_id
            if reserved:
                vendor_id = _next_vendor_id()
                decision["vendor_id"] = vendor_id
            label = {"approved": "Approved", "rejected": "Rejected", "vendor_action": "Waiting on vendor",
                     "internal_review": "Waiting on review"}[decision["pending_kind"] or decision["status"]]
            return f"{label}. {decision['headline']}", decision
        _stage(run_id, "decision", deciding)

        def notify():
            message = decide.vendor_message(decision, sub, run_id, vendor_id)
            if message is None:
                return "No valid contact email, so procurement must reach the vendor by phone.", None
            return f"Email queued to {message['to']}: \"{message['subject']}\"", message
        message = _stage(run_id, "notify", notify)

        result = {"decision": decision, "checks": all_checks, "message": message, "risk": risk_score,
                  "registry": registry.current_snapshots(),
                  "duration_ms": int((time.monotonic() - started) * 1000)}
        with db.transaction() as t:
            if vendor_id:
                _add_vendor(t, run_id, sub, vendor_id)
            if message:
                _queue_email(t, run_id, message)
            t.execute("UPDATE runs SET status=?, pending_kind=?, finished_at=?, result=?, risk_chance=?, risk_band=? "
                      "WHERE id=?", (decision["status"], decision["pending_kind"], db.now(), db.dumps(result),
                                     risk_score["chance"] if risk_score else None,
                                     risk_score["band"] if risk_score else None, run_id))
            db.audit(run_id, "decision", status=decision["status"], pending_kind=decision["pending_kind"],
                     blockers=[b["id"] for b in decision["blockers"]], registry=result["registry"])
    finally:
        if reserved:
            _vendor_lock.release()
    emit(run_id, "complete", "done", decision["status"])


def _next_vendor_id() -> str:
    numbers = [int(r[0][2:]) for r in db.conn().execute("SELECT id FROM vendors WHERE id LIKE 'V-%'").fetchall()
               if r[0][2:].isdigit()]
    return f"V-{max(numbers, default=1000) + 1}"


def _add_vendor(t, run_id: str, sub: dict, vendor_id: str) -> None:
    country = rules.get(sub, "company.country")
    registry.add_vendor(t, vendor_id, rules.get(sub, "company.legal_name"), country, rules.get(sub, "tax.tax_id"),
                        registry.bank_key(sub.get("bank") or {}, country) or "", run_id, db.now())
    db.audit(run_id, "vendor_created", vendor_id=vendor_id)


def _queue_email(t, run_id: str, message: dict) -> None:
    t.execute("INSERT INTO outbox (run_id, at, to_addr, subject, body) VALUES (?,?,?,?,?)",
              (run_id, db.now(), message["to"], message["subject"], message["body"]))
    db.audit(run_id, "vendor_notified", to=message["to"], subject=message["subject"])


# The parts of a submission whose change by one staff member means someone else must approve (security H1):
# where the money goes, and who is told about it (and later called to confirm a bank change).
GUARDED_SECTIONS = ("bank", "contact")
GUARDED_FIELDS = {"bank": frozenset(Bank.model_fields), "contact": frozenset(Contact.model_fields)}
SELF_APPROVAL = ("You sent this submission, or changed its bank or contact details in a correction, so someone "
                 "else must approve this run.")


def changed_sections(before: dict, after: dict) -> list[str]:
    """Which guarded sections a correction changed (empty values and missing ones count as the same).

    Compared: the fields the forms have today, plus any key the newer submission still holds. An Indian run
    stored before ADR-0009 holds bank.bank_country "IN", which today's Bank model drops; dropping it is not a
    bank change. Two stored pre-ADR runs (say an IBAN changed by staff) are still compared key by key."""
    def clean(section, kept):
        # A phone is compared as stored (tidy_phone): an older run's "+91  98200 11223" is not a change.
        return {k: (tidy_phone(v) if k == "phone" else v) for k, v in (section or {}).items()
                if k in kept and v not in (None, "")}
    changed = []
    for name in GUARDED_SECTIONS:
        old, new = (before or {}).get(name) or {}, (after or {}).get(name) or {}
        kept = GUARDED_FIELDS[name] | set(new)
        if clean(old, kept) != clean(new, kept):
            changed.append(name)
    return changed


def guarded_changes_by(run_id: str) -> list[str]:
    """The people (audit actors) who sent a correction in this run's chain that changed its bank or contact
    details. Older audit lines, written before `changed` was recorded, are worked out from the runs."""
    c = db.conn()
    chain, current, seen = [], run_id, set()
    while current and current not in seen:
        seen.add(current)
        row = c.execute("SELECT id, parent_id, submission FROM runs WHERE id = ?", (current,)).fetchone()
        if row is None:
            break
        chain.append(dict(row))
        current = row["parent_id"]
    by_id = {r["id"]: r for r in chain}
    people = []
    for run in chain:
        if not run["parent_id"]:
            continue
        for line in c.execute("SELECT actor, detail FROM audit WHERE run_id = ? AND action = 'submission_received'",
                              (run["id"],)).fetchall():
            detail = db.loads(line["detail"]) or {}
            changed = detail.get("changed")
            if changed is None:
                parent = by_id.get(run["parent_id"]) or c.execute(
                    "SELECT submission FROM runs WHERE id = ?", (run["parent_id"],)).fetchone()
                changed = changed_sections(db.loads(parent["submission"]) if parent else {},
                                           db.loads(run["submission"]))
            if changed and line["actor"] and line["actor"] not in people:
                people.append(line["actor"])
    return people


def staff_guarded_changes(run_id: str) -> list[str]:
    """`guarded_changes_by`, without the vendor's own corrections (a vendor account, or the plain "vendor")."""
    return _staff_only(guarded_changes_by(run_id))


def _staff_only(people: list[str]) -> list[str]:
    """Drop the vendor's own actors: the plain "vendor" and "demo", and any vendor account's email."""
    people = [p for p in people if p and p not in ("vendor", "demo")]
    if not people:
        return []
    marks = ", ".join("?" for _ in people)
    vendors = {r[0] for r in db.conn().execute(
        f"SELECT email FROM users WHERE role = 'vendor' AND email IN ({marks})", tuple(people)).fetchall()}
    return [p for p in people if p not in vendors]


def staff_submitter(run_id: str) -> str | None:
    """The staff member who sent the first submission of this run's chain (the staff form), or None: a vendor
    sent it, or it is a built-in sample (the demo approves those; demo mode off refuses them anyway)."""
    c = db.conn()
    row, seen = c.execute("SELECT id, source, parent_id FROM runs WHERE id = ?", (run_id,)).fetchone(), set()
    if row is None or is_sample_run(c, row):
        return None
    while row["parent_id"] and row["id"] not in seen:
        seen.add(row["id"])
        parent = c.execute("SELECT id, source, parent_id FROM runs WHERE id = ?", (row["parent_id"],)).fetchone()
        if parent is None:
            break
        row = parent
    line = c.execute("SELECT actor FROM audit WHERE run_id = ? AND action = 'submission_received' ORDER BY id",
                     (row["id"],)).fetchone()
    found = _staff_only([line["actor"]]) if line else []
    return found[0] if found else None


def cannot_approve(run_id: str) -> list[str]:
    """Everyone who may not approve this run alone (two people, security H1 and final review I2): staff who
    changed its bank or contact details in a correction, and the staff member who sent it in the first place.
    Rejecting stays open to them (it never moves money). `review` refuses with SELF_APPROVAL; the run page uses
    the same list to grey out Approve."""
    people = staff_guarded_changes(run_id)
    submitter = staff_submitter(run_id)
    return people + ([submitter] if submitter and submitter not in people else [])


class SelfApproval(ValueError):
    """The approver sent this run, or changed its bank or contact details, themselves."""


def review(run_id: str, action: str, user: dict, note: str) -> dict:
    """A procurement reviewer settles a run that was waiting on internal review. Approving needs someone other
    than whoever sent the run or changed its bank or contact details in a correction (`cannot_approve`;
    rejecting never moves money)."""
    reviewer = user["name"]
    c = db.conn()
    row = c.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise LookupError(run_id)
    if row["status"] != "pending" or row["pending_kind"] != "internal_review":
        raise ValueError("Only runs waiting on internal review can be reviewed.")
    if action == "approve" and user["email"] in cannot_approve(run_id):
        raise SelfApproval(SELF_APPROVAL)
    sub = json.loads(row["submission"])
    result = json.loads(row["result"])
    decision = copy.deepcopy(result["decision"])
    decision["status"] = "approved" if action == "approve" else "rejected"
    decision["pending_kind"] = None
    decision["headline"] = f"{'Approved' if action == 'approve' else 'Rejected'} by {reviewer} after review: {note}"
    with _vendor_lock, db.transaction() as t:
        vendor_id = _next_vendor_id() if action == "approve" else None
        if vendor_id:
            decision["vendor_id"] = vendor_id
            _add_vendor(t, run_id, sub, vendor_id)
        if action != "approve":
            decision["blockers"] = [{"id": "reviewer_rejected", "title": "Reviewer decision", "reason": note}]
        message = decide.vendor_message(decision, sub, run_id, vendor_id)
        if message:
            _queue_email(t, run_id, message)
        result["decision"] = decision
        result["message"] = message
        result["review"] = {"action": action, "reviewer": reviewer, "note": note, "at": db.now()}
        t.execute("UPDATE runs SET status=?, pending_kind=NULL, result=? WHERE id=?",
                  (decision["status"], db.dumps(result), run_id))
        db.audit(run_id, f"review_{action}", actor=user["email"], note=note, vendor_id=vendor_id)
    emit(run_id, "review", "done", f"{reviewer}: {action} - {note}", result["review"])
    return result


def recheck(run_id: str) -> dict:
    """Re-run the outside-list checks (tax registry, sanctions) for a finished run: once against the
    exact snapshots it used, which must reproduce what was recorded, and once against today's lists,
    which shows whether anything has changed since (e.g. the vendor was added to a sanctions list)."""
    row = db.conn().execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise LookupError(run_id)
    result = db.loads(row["result"])
    if not result:
        raise ValueError("This run hasn't finished yet.")
    ctx = rules.Ctx(sub=json.loads(row["submission"]), docs={}, conn=db.conn())
    ids = {item["id"] for item in rules.check_registry(ctx)}
    recorded = {c["id"]: c["result"] for c in result["checks"] if c["id"] in ids}
    used = result.get("registry")
    with registry.as_of(used):
        then = {c["id"]: c["result"] for c in rules.check_registry(ctx)} if used else None
    today = {c["id"]: c["result"] for c in rules.check_registry(ctx)}
    return {"run_id": run_id, "snapshots": used, "today_snapshots": registry.current_snapshots(),
            "recorded": recorded, "as_of_run": then, "today": today,
            "reproduced": then == recorded if then is not None else None,
            "changed_since": sorted(k for k in today if today[k] != recorded.get(k))}
