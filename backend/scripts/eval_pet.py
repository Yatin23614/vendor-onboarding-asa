"""Test Pip's retrieval against questions with known answers.

    python -m scripts.eval_pet retrieval [--export]

Run from backend/. Questions live in evals/pet/questions.json: answerable ones name the help chunk that holds
the answer, and "refuse" ones must not be answered from the help pages at all.
`retrieval` prints the hit rate (an expected chunk is in the top 3) and precision@3 (share of the top-3
chunks that are expected ones). `--export` also writes the files that
senior-prompt-engineer/scripts/rag_evaluator.py reads, into var/evals/.
"""

import argparse
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.pet import helpdocs, retrieve  # noqa: E402

QUESTIONS = BACKEND / "evals" / "pet" / "questions.json"
OUT = BACKEND / "var" / "evals"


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
    leaked = [c["id"] for c in refused if retrieve.search(c["question"])]
    print(f"answerable cases: {len(answerable)}  refuse cases: {len(refused)}")
    print(f"hit rate: {hits / len(answerable):.3f}  precision@3: {precision / len(answerable):.3f}")
    print(f"refuse cases that still retrieve something (Pip's router must stop these): {len(leaked)} {leaked}")
    return {"rows": rows, "by_id": by_id, "hit_rate": hits / len(answerable), "precision_at_3": precision / len(answerable)}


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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("retrieval", help="hit rate and precision@3 of the help search")
    r.add_argument("--export", action="store_true", help="also write the rag_evaluator input files")
    args = parser.parse_args(argv)
    result = run()
    if args.export:
        export(result)


if __name__ == "__main__":
    main()
