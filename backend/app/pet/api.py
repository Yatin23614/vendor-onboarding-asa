"""POST /api/pet/hint: what Pip says about the step a vendor is filling in.

Reads only the request body: the step and the form so far. No run, no stored data, no registry, risk or
document check. Every pause in typing calls it, so each account gets 120 calls a minute."""

import json
import threading
from collections import deque
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ValidationError

from app import auth
from app.pet import answer, spotter, steps

pet_router = APIRouter(prefix="/api/pet")

HINTS_PER_MINUTE = 120
BREAK = "Pip needs a short break. Try again in a few minutes."
MAX_FORM_BYTES = 32 * 1024
MAX_BODY_BYTES = MAX_FORM_BYTES + 1024  # the form plus the room for the step and the JSON around it
MODEL_HINT = "This step often needs a correction. Check it once more before you go on."

# Counted in memory, per process: with several worker processes each one keeps its own count, so the
# real limit is the number of processes times 120 a minute.
_calls: dict[int, deque] = {}
_lock = threading.Lock()


ASKS_PER_WINDOW = 20
ASK_WINDOW_SECONDS = 600
MAX_QUESTION = 500
_asks: dict[int, deque] = {}  # the same in-memory, per-process count as the hint route, over ten minutes


class AskRequest(BaseModel):
    question: str
    step: str | None = None


class HintRequest(BaseModel):
    step: Literal["company", "tax", "bank", "contact", "documents"]
    form: dict


def _within_limit(user_id: int) -> bool:
    now = auth._now().timestamp()
    with _lock:
        calls = _calls.setdefault(user_id, deque())
        while calls and calls[0] <= now - 60:
            calls.popleft()
        if len(calls) >= HINTS_PER_MINUTE:
            return False
        calls.append(now)
        if len(_calls) > 10_000:  # forget accounts that have been quiet for a minute
            for key in [k for k, v in _calls.items() if not v or v[-1] <= now - 60]:
                del _calls[key]
        return True


def _asks_within_limit(user_id: int) -> bool:
    now = auth._now().timestamp()
    with _lock:
        calls = _asks.setdefault(user_id, deque())
        while calls and calls[0] <= now - ASK_WINDOW_SECONDS:
            calls.popleft()
        if len(calls) >= ASKS_PER_WINDOW:
            return False
        calls.append(now)
        if len(_asks) > 10_000:
            for key in [k for k, v in _asks.items() if not v or v[-1] <= now - ASK_WINDOW_SECONDS]:
                del _asks[key]
        return True


async def _read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise HTTPException(413, "This form is too large.")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise HTTPException(413, "This form is too large.")
    return body


@pet_router.post("/hint")
async def hint(request: Request, user: dict = Depends(auth.current_user)):
    if not _within_limit(user["id"]):
        raise HTTPException(429, BREAK)
    body = await _read_body(request)
    try:
        data = HintRequest.model_validate(json.loads(body))
    except (ValueError, ValidationError) as error:
        raise HTTPException(422, "Send a step and the form so far.") from error
    if len(json.dumps(data.form)) > MAX_FORM_BYTES:
        raise HTTPException(422, "This form is too large.")

    step, form = data.step, steps.normalize_form(data.form)
    hints = [{**h, "source": "rule"} for h in steps.rule_hints(step, form)]
    empty = steps.is_empty(step, form)
    if not hints and not empty:  # the network only speaks when the rules have nothing to say about the step
        chance = spotter.chance(step, form)
        if chance is not None and chance >= spotter.WARN_AT:
            hints.append({"field": step, "text": MODEL_HINT, "source": "model"})
    mood = "idle" if empty else "worried" if hints else "happy"
    return {"mood": mood, "hints": hints}


@pet_router.post("/ask")
async def ask(request: Request, user: dict = Depends(auth.current_user)):
    body = await _read_body(request)
    try:
        data = AskRequest.model_validate(json.loads(body))
    except (ValueError, ValidationError) as error:
        raise HTTPException(422, "Send a question.") from error
    question = data.question.strip()
    if not question or len(question) > MAX_QUESTION:
        raise HTTPException(422, f"Ask a question of up to {MAX_QUESTION} characters.")
    if not _asks_within_limit(user["id"]):
        raise HTTPException(429, BREAK)
    return await run_in_threadpool(answer.ask, question, data.step, user.get("company_name"))
