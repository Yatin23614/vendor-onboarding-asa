"""Proof for ADR-0002: local-first reading gives the same decisions as LLM-first.

Every sample scenario (and its resubmission) runs twice, once in each read order, each in a fresh
database. The LLM is replaced by its recorded answers (tests/fixtures/llm_answers.json, the real
Gemini readings of every sample document), so the comparison is repeatable and needs no network.
Decisions and every check row must be identical.
"""

import json
import os
import tempfile
from pathlib import Path

from app import db, llm, samples

ANSWERS = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "llm_answers.json"


class RecordedLlm:
    """Stands in for the LLM: answers come from the cache it fills; anything unrecorded is a miss."""

    def __init__(self, model: str):
        self.model = model
        self.last_error = None
        self.calls = 0

    def complete_json(self, system, user, images=None):
        self.calls += 1
        self.last_error = "no recorded answer"
        return None


def _signature(result: dict) -> dict:
    decision = result["decision"]
    return {"status": decision["status"], "pending_kind": decision["pending_kind"],
            "checks": sorted(f"{c['id']}={c['result']}" for c in result["checks"])}


def _run_scenario(name: str, mode: str) -> dict:
    from app import pipeline

    os.environ["VO_READ_MODE"] = mode
    data, files = samples.load(name)
    attempts = []
    run_id = pipeline.create_run(pipeline.submission(data), files, source=f"sample:{name}", background=False)
    attempts.append(run_id)
    patch = samples.load_patch(name)
    if patch:
        row = dict(db.conn().execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
        row["submission"] = json.loads(row["submission"])
        new_id = pipeline.create_run(pipeline.submission(pipeline.merge(row["submission"], patch[0])), patch[1],
                                     source="resubmission", parent=row, background=False)
        attempts.append(new_id)

    out = []
    for rid in attempts:
        row = db.conn().execute("SELECT result FROM runs WHERE id = ?", (rid,)).fetchone()
        result = json.loads(row["result"])
        event = db.conn().execute("SELECT data FROM events WHERE run_id = ? AND stage = 'documents' "
                                  "AND state = 'done'", (rid,)).fetchone()
        docs = [{"type": e["type"], "reader": e.get("reader"), "method": e["method"],
                 "escalated_because": e.get("escalated_because") or []}
                for e in json.loads(event[0])["extractions"]]
        out.append({"signature": _signature(result), "documents": docs})
    return {"attempts": out}


def compare(answers: Path = ANSWERS) -> dict:
    recorded = json.loads(answers.read_text())
    model = next(iter(recorded)).split(":")[1]  # keys are <sha256>:<model>:p<prompt version>
    saved_env = {k: os.environ.get(k) for k in ("VO_READ_MODE", "VO_LLM", "VO_STAGE_DELAY", "VO_TODAY")}
    os.environ.update({"VO_STAGE_DELAY": "0", "VO_TODAY": os.environ.get("VO_TODAY", "2026-11-29")})
    os.environ.pop("VO_LLM", None)
    fake = RecordedLlm(model)
    real_client = llm.client_from_env
    llm.client_from_env = lambda: fake
    scenarios = []
    try:
        for sample in samples.list_samples():
            row = {"name": sample["name"]}
            for mode in ("llm_first", "local_first"):
                with tempfile.TemporaryDirectory() as tmp:
                    db.reset_for_tests(Path(tmp))
                    (db.VAR / "extract_cache.json").write_text(json.dumps(recorded))
                    fake.calls = 0
                    row[mode] = _run_scenario(sample["name"], mode)
                    row[mode]["misses"] = fake.calls
            row["same"] = ([a["signature"] for a in row["llm_first"]["attempts"]]
                           == [a["signature"] for a in row["local_first"]["attempts"]])
            scenarios.append(row)
    finally:
        llm.client_from_env = real_client
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    documents = [d for s in scenarios for a in s["local_first"]["attempts"] for d in a["documents"]]
    local = sum(1 for d in documents if d["reader"] == "local")
    return {
        "scenarios": scenarios,
        "runs": sum(len(s["local_first"]["attempts"]) for s in scenarios),
        "identical": sum(1 for s in scenarios if s["same"]),
        "documents": len(documents),
        "read_locally": local,
        "llm_calls_saved": round(local / len(documents), 3) if documents else 0.0,
        "unrecorded_llm_calls": sum(s[m]["misses"] for s in scenarios for m in ("llm_first", "local_first")),
    }
