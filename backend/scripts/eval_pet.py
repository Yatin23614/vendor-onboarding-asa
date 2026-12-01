"""Test Pip's retrieval against questions with known answers.

    python -m scripts.eval_pet retrieval [--export]
    python -m scripts.eval_pet answers [--save-baseline] [--pause SECONDS]
    python -m scripts.eval_pet compare FILE [--base BASELINE]

Run from backend/. Questions live in evals/pet/questions.json: answerable ones name the help chunk that holds
the answer, and "refuse" ones must not be answered from the help pages at all.
`retrieval` prints the hit rate (an expected chunk is in the top 3) and precision@3 (share of the top-3
chunks that are expected ones). `--export` also writes the files that
senior-prompt-engineer/scripts/rag_evaluator.py reads, into var/evals/.
`answers` asks every question through answer.ask with the live LLM (VO_LLM=on), on a fresh scratch database so
no old cached answer is replayed. Per case it scores: grounded (the cited chunks are among the expected ones),
must_include (every word is in the answer), refused (a refuse case got the refusal or the "don't know" text,
with no LLM call) and no banned words. Results go to var/evals/pet_answers.json; `--save-baseline` also writes
pet_answers_baseline.json. `compare FILE` fails if a case that passes in the baseline fails now.
"""

import argparse
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.pet import helpdocs, retrieve  # noqa: E402

REFUSAL = ""  # set in answers(): the exact refusal text
BASELINE = BACKEND / "var" / "evals" / "pet_answers_baseline.json"

QUESTIONS = BACKEND / "evals" / "pet" / "questions.json"
HELDOUT = BACKEND / "evals" / "pet" / "questions_heldout.json"
OUT = BACKEND / "var" / "evals"


def heldout_rate() -> float:
    """Questions written without seeing the pages. A hit: any chunk of the labelled page is in the top 3."""
    cases = json.loads(HELDOUT.read_text(encoding="utf-8"))
    hits = 0
    for case in cases:
        got = {c.page for c, _ in retrieve.search(case["question"])}
        hits += case["topic"] in got
        if case["topic"] not in got:
            print(f"  HELD-OUT MISS {case['id']}: {case['question']!r} -> {sorted(got)}")
    rate = hits / len(cases)
    print(f"held-out hit rate (page level): {rate:.3f} ({hits}/{len(cases)})")
    return rate


def run() -> dict:
    cases = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    by_id = {c.id: c for c in helpdocs.chunks()}
    answerable = [c for c in cases if not c.get("refuse")]
    rows, hits, precision = [], 0, 0.0
    for case in answerable:
        top = retrieve.search(case["question"])
        wanted = set(case["expected_sources"])
        got = [c.id for c, _ in top]
        hit = bool(wanted & set(got))
        hits += hit
        precision += sum(i in wanted for i in got) / 3  # a short list counts as misses
        rows.append({"case": case, "top": top, "hit": hit})
        if not hit:
            print(f"  MISS {case['id']}: {case['question']!r} -> {got}")
    refused = [c for c in cases if c.get("refuse")]
    tops = {c["id"]: (retrieve.search(c["question"]) or [(None, 0.0)])[0][1] for c in refused}
    leaked = [i for i, s in tops.items() if s]
    print(f"answerable cases: {len(answerable)}  refuse cases: {len(refused)}")
    print(f"hit rate: {hits / len(answerable):.3f}  precision@3: {precision / len(answerable):.3f}")
    print(f"refuse cases that still retrieve something (the router must stop these): {len(leaked)} of {len(refused)}")
    for case in refused:
        print(f"  {case['id']} top score {tops[case['id']]:.2f}  {case['question']!r}")
    held = heldout_rate()
    return {"heldout_hit_rate": held, "rows": rows, "by_id": by_id, "hit_rate": hits / len(answerable), "precision_at_3": precision / len(answerable)}


def export(result: dict) -> tuple[Path, Path]:
    """rag_evaluator format: questions [{id, question, answer}], contexts [{question_id, content}]."""
    OUT.mkdir(parents=True, exist_ok=True)
    by_id, questions, contexts = result["by_id"], [], []
    for row in result["rows"]:
        case = row["case"]
        questions.append({"id": case["id"], "question": case["question"],
                          "answer": " ".join(by_id[s].text for s in case["expected_sources"])})
        for chunk, _ in row["top"]:
            contexts.append({"question_id": case["id"], "content": chunk.text})
    q_path, c_path = OUT / "pet_questions.json", OUT / "pet_contexts.json"
    q_path.write_text(json.dumps(questions, indent=1, ensure_ascii=False), encoding="utf-8")
    c_path.write_text(json.dumps(contexts, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {q_path} and {c_path}")
    return q_path, c_path


def _score_case(case: dict, got: dict, banned) -> dict:
    text = got["answer"]
    row = {"id": case["id"], "question": case["question"], "used": got["used"], "answer": text,
           "sources": [x["id"] for x in got["sources"]], "banned": bool(banned(text))}
    if case.get("refuse"):
        row["refused"] = got["used"] == "none" and got["answer"] == REFUSAL  # "I don't know" is not a refusal
        row["pass"] = row["refused"] and not row["banned"]
    else:
        wanted = set(case["expected_sources"])
        row["grounded"] = bool(row["sources"]) and set(row["sources"]) <= wanted
        row["must_include"] = all(w.lower() in text.lower() for w in case["must_include"])
        row["pass"] = row["grounded"] and row["must_include"] and not row["banned"]
    return row


def answers(save_baseline: bool, pause: float) -> dict:
    import os
    import tempfile
    import time

    os.environ.setdefault("VO_LLM", "on")
    from app import db, llm
    from app.pet import answer, guard
    global REFUSAL
    REFUSAL = guard.REFUSAL

    if os.environ.get("VO_LLM") == "off" or llm.client_from_env() is None:
        print("not run: VO_LLM is off")
        sys.exit(2)
    db.reset_for_tests(Path(tempfile.mkdtemp(prefix="pet_eval_")))  # a scratch database: no cached answers
    cases = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    rows = []
    for case in cases:
        rows.append(_score_case(case, answer.ask(case["question"], case.get("step")), guard.BANNED.search))
        time.sleep(pause)
    held = []
    for case in json.loads(HELDOUT.read_text(encoding="utf-8")):
        got = answer.ask(case["question"], None)
        pages = {x["id"].split("#")[0] for x in got["sources"]}
        held.append({"id": case["id"], "question": case["question"], "topic": case["topic"], "used": got["used"],
                     "answer": got["answer"], "sources": [x["id"] for x in got["sources"]],
                     "on_topic": case["topic"] in pages, "banned": bool(guard.BANNED.search(got["answer"]))})
        time.sleep(pause)
    answerable = [r for r in rows if "grounded" in r]
    refuse = [r for r in rows if "refused" in r]
    used = {u: sum(r["used"] == u for r in rows + held) for u in ("llm", "fallback", "none")}
    summary = {
        "answerable": len(answerable), "refuse": len(refuse), "used": used,
        "grounded_rate": round(sum(r["grounded"] for r in answerable) / len(answerable), 3),
        "must_include_rate": round(sum(r["must_include"] for r in answerable) / len(answerable), 3),
        "pass_rate": round(sum(r["pass"] for r in answerable) / len(answerable), 3),
        "refused": sum(r["refused"] for r in refuse),
        "banned_words": sum(r["banned"] for r in rows + held),
        "llm_answers_of_answerable": sum(r["used"] == "llm" for r in answerable),
        "heldout": len(held), "heldout_on_topic": sum(h["on_topic"] for h in held),
        "heldout_llm": sum(h["used"] == "llm" for h in held),
        "model": llm.client_from_env().model, "prompt_version": answer.prompt_version(),
    }
    result = {"summary": summary, "cases": rows, "heldout": held}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "pet_answers.json").write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    if save_baseline:
        BASELINE.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"baseline saved to {BASELINE}")
    print(json.dumps(summary, indent=1))
    for r in rows:
        if not r["pass"]:
            print(f"  FAIL {r['id']} ({r['used']}): {r['question']!r} -> {r['answer'][:90]!r} {r['sources']}")
    if used["llm"] == 0:
        print("warning: the LLM gave no usable answer; every answer above is the fallback")
    return result


def compare(path: str, base: str | None) -> int:
    new = json.loads(Path(path).read_text(encoding="utf-8"))
    old = json.loads(Path(base or BASELINE).read_text(encoding="utf-8"))
    now = {c["id"]: c for c in new["cases"]}
    lost = [c["id"] for c in old["cases"] if c["pass"] and not now.get(c["id"], {}).get("pass")]
    gained = [i for i, c in now.items() if c["pass"] and not next((o["pass"] for o in old["cases"] if o["id"] == i), False)]
    for key in ("grounded_rate", "must_include_rate", "refused", "banned_words"):
        print(f"{key}: {old['summary'][key]} -> {new['summary'][key]}")
    print(f"lost: {lost}  gained: {gained}")
    if new["summary"]["banned_words"] > old["summary"]["banned_words"]:
        lost.append("banned_words")
    return 1 if lost else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("retrieval", help="hit rate and precision@3 of the help search")
    r.add_argument("--export", action="store_true", help="also write the rag_evaluator input files")
    a = sub.add_parser("answers", help="ask every question with the live LLM and score the answers")
    a.add_argument("--save-baseline", action="store_true")
    a.add_argument("--pause", type=float, default=1.0, help="seconds between calls (free-tier limits)")
    c = sub.add_parser("compare", help="fail if a case that passes in the baseline fails in FILE")
    c.add_argument("file")
    c.add_argument("--base")
    args = parser.parse_args(argv)
    if args.command == "answers":
        answers(args.save_baseline, args.pause)
        return
    if args.command == "compare":
        sys.exit(compare(args.file, args.base))
    result = run()
    if args.export:
        export(result)


if __name__ == "__main__":
    main()
