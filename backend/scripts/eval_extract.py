"""Test the document-reading prompt (extract.SYSTEM) against documents whose printed values are known.

    python -m scripts.eval_extract build                    make the test set (after changing the samples)
    python -m scripts.eval_extract run [--prompt FILE]      read every document with the live LLM, then score
    python -m scripts.eval_extract score ANSWERS            score saved answers
    python -m scripts.eval_extract compare NEW [--base B]   the no-regression gate (default base: baseline.json)

Run from backend/. Everything lives in evals/extract/:
- eval_set.json: one case per document, with the type and field values actually printed on it, taken
  from make_samples while it draws each page (not from a model's reading).
- heldout/: damaged copies of six sample pages. Lightly damaged ones (tilted or shrunk, then resaved)
  must still be read in full. Badly damaged ones (blurred, or a dark blurry photo) are marked
  "unreadable": leaving fields out is right, and any value that isn't the printed one is a guess.
- baseline.json: the score of the prompt in the app today. A changed prompt ships only if `compare`
  passes: no document that was read right may be read wrong, and no more values may be guessed.

`run` uses the app's own request (extract.ask_model) with no cache, so it measures the prompt, not
old answers. Free-tier keys allow a few requests a minute: 48 documents take about 5 minutes.
"""

import argparse
import contextlib
import hashlib
import io
import json
import re
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
EVAL_DIR = BACKEND / "evals" / "extract"
EVAL_SET = EVAL_DIR / "eval_set.json"
HELDOUT = EVAL_DIR / "heldout"
BASELINE = EVAL_DIR / "baseline.json"
RUNS = BACKEND / "var" / "evals"

# Printed label -> field name, per document type.
LABEL_FIELD = {
    "bank_letter": {"account holder": "account_holder", "account name": "account_holder",
                    "kontoinhaber / account holder": "account_holder", "account number": "account_number",
                    "aba routing number": "routing_number", "bic": "swift", "bank name": "bank_name",
                    "bank": "bank_name", "date": "letter_date", "datum / date": "letter_date", "iban": "iban",
                    "ifsc": "ifsc", "sort code": "sort_code"},
    "incorporation_certificate": {"company name": "legal_name", "name of company": "legal_name",
                                  "company number": "registration_number",
                                  "corporate identity number": "registration_number", "hrb": "registration_number",
                                  "registration number": "registration_number",
                                  "date of incorporation": "incorporation_date", "jurisdiction": "jurisdiction",
                                  "register court": "jurisdiction"},
    "insurance_certificate": {"named insured": "insured_name", "policy number": "policy_number", "insurer": "insurer",
                              "each occurrence limit": "coverage_amount", "expiry date": "expiry_date"},
    "tax_certificate": {"gstin": "tax_id", "employer identification number": "tax_id", "ust-idnr": "tax_id",
                        "vat registration number": "tax_id", "legal name": "legal_name", "name": "legal_name",
                        "trade name": "trade_name", "address": "address", "principal place of business": "address",
                        "status": "registration_status", "date of issue": "issue_date", "effective date": "issue_date",
                        "date": "issue_date"},
}
HELDOUT_SOURCES = ["03_edge_personal_bank_account/bank_letter_company.pdf", "06_edge_shared_bank_account/bank_letter.pdf",
                   "05_edge_borrowed_gstin/gst_certificate.pdf", "06_edge_shared_bank_account/w9.pdf",
                   "03_edge_personal_bank_account/companies_house.pdf", "01_happy_india/insurance_certificate.pdf"]
# The original photo's printed values: the same cheque, clearly scanned, is in the same scenario.
PHOTO_TRUTH = {"09_edge_blurry_photo/cheque_photo.pdf": "09_edge_blurry_photo/cancelled_cheque.pdf"}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ------------------------------------------------------------------ build

def _printed_rows() -> list[dict]:
    """Run make_samples into a scratch folder, recording the rows drawn on every page and what was done to it."""
    from scripts import make_samples as ms

    truth, files = {}, []
    originals = {n: getattr(ms, n) for n in ("draw_doc", "scanned", "photo_of", "edited_scan", "scenario", "SAMPLES", "DATA")}

    def draw_doc(title, issuer, rows, footer, *a, **k):
        pdf = originals["draw_doc"](title, issuer, rows, footer, *a, **k)
        truth[_sha(pdf)] = {"title": title, "rows": [list(r) for r in rows], "kind": "text"}
        return pdf

    def image_of(name, kind):
        def wrapped(pdf, *a, **k):
            out = originals[name](pdf, *a, **k)
            truth[_sha(out)] = {**truth[_sha(pdf)], "kind": kind}
            return out
        return wrapped

    def edited_scan(genuine, altered, row):
        out = originals["edited_scan"](genuine, altered, row)
        truth[_sha(out)] = {**truth[_sha(altered)], "kind": "edited_scan"}  # what the page shows now
        return out

    def scenario(name, meta, submission, docs, resubmission=None):
        declared = {**{v: k for k, v in submission.get("documents", {}).items()},
                    **{v: k for k, v in (resubmission or {}).get("documents", {}).items()}}
        for filename, content in docs.items():
            files.append({"id": f"{name}/{filename}", "declared": declared.get(filename),
                          **truth.get(_sha(content), {"kind": "unknown", "title": "", "rows": []})})

    with tempfile.TemporaryDirectory() as scratch:
        ms.SAMPLES, ms.DATA = Path(scratch) / "samples", Path(scratch) / "data"
        ms.DATA.mkdir()
        ms.draw_doc, ms.edited_scan, ms.scenario = draw_doc, edited_scan, scenario
        ms.scanned, ms.photo_of = image_of("scanned", "scan"), image_of("photo_of", "photo")
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                ms.build()
        finally:
            for n, v in originals.items():
                setattr(ms, n, v)
    unknown = [f["id"] for f in files if f["kind"] == "unknown"]
    if unknown:
        raise SystemExit(f"no printed rows recorded for {unknown}: make_samples drew them some other way")
    return files


def _expected(doc: dict) -> tuple[str, dict]:
    if "invoice" in doc["title"].lower():
        return "invoice", {}  # what an invoice says isn't used; only spotting it matters
    fields = {}
    for label, value in doc["rows"]:
        field = LABEL_FIELD[doc["declared"]].get(label.lower())
        if field and value not in ("-", ""):
            fields.setdefault(field, value)
    return doc["declared"], fields


def _photo(image):
    """Like the blurry cheque photo: tilted, very blurred, dark, small."""
    from PIL import ImageFilter

    from app import scan

    image = scan.degrade(image, "tilt4").filter(ImageFilter.GaussianBlur(6)).point(lambda v: int(v * 0.32))
    return image.resize((image.width * 2 // 3, image.height * 2 // 3))


def _damage():
    from app import scan

    return {"kept_tilt3": lambda i: scan.degrade(scan.degrade(i, "tilt3"), "jpeg"),
            "kept_small75": lambda i: scan.degrade(scan.degrade(i, "small75"), "jpeg"),
            "spoiled_blur5": lambda i: scan.degrade(i, "blur5"),
            "spoiled_photo": _photo}


def build() -> list[dict]:
    from PIL import Image

    from app import extract, samples

    cases = []
    for doc in _printed_rows():
        path = samples.SAMPLES / doc["id"]
        expected_type, fields = _expected(doc)
        cases.append({"id": doc["id"], "path": str(path.relative_to(BACKEND)), "sha256": _sha(path.read_bytes()),
                      "declared": doc["declared"], "kind": doc["kind"], "expected_type": expected_type,
                      "expected_fields": fields, "unreadable": False})
    by_id = {c["id"]: c for c in cases}
    for photo, clear in PHOTO_TRUTH.items():
        by_id[photo].update(unreadable=True, expected_fields=by_id[clear]["expected_fields"])

    HELDOUT.mkdir(parents=True, exist_ok=True)
    for old in HELDOUT.glob("*.pdf"):
        old.unlink()
    damage = _damage()
    for n, source in enumerate(HELDOUT_SOURCES):
        base = by_id[source]
        page = Image.open(io.BytesIO(extract.page_images(samples.SAMPLES / source, limit=1)[0])).convert("RGB")
        # Pages 0 and 2 get all four kinds of damage, the others one kept and one spoiled.
        names = list(damage) if n in (0, 2) else [k for k in damage if k.startswith("kept") == (n % 2 == 0)]
        for name in names:
            buf = io.BytesIO()
            damage[name](page).save(buf, "PDF", resolution=150)
            path = HELDOUT / f"{Path(source).stem}_{n}_{name}.pdf"
            path.write_bytes(buf.getvalue())
            cases.append({"id": f"heldout/{path.name}", "path": str(path.relative_to(BACKEND)),
                          "sha256": _sha(buf.getvalue()), "declared": base["declared"], "kind": name,
                          "expected_type": base["expected_type"], "expected_fields": base["expected_fields"],
                          "unreadable": name.startswith("spoiled")})
    EVAL_SET.write_text(json.dumps(cases, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(cases)} cases: {dict(Counter(c['kind'] for c in cases))}; "
          f"{sum(len(c['expected_fields']) for c in cases if not c['unreadable'])} fields to read, "
          f"{sum(c['unreadable'] for c in cases)} unreadable pages")
    return cases


# ------------------------------------------------------------------ run

def run(prompt: str, out: Path, pause: float) -> dict:
    from app import extract, llm

    cases = load()
    answers = json.loads(out.read_text()) if out.exists() else {}  # resumes an interrupted run
    client = llm.client_from_env()
    if client is None:
        raise SystemExit("no LLM configured (VO_LLM is off or no key)")
    print(f"model {client.model}; {len(cases) - len(answers)} documents to read", flush=True)
    for case in cases:
        if case["sha256"] in answers:
            continue
        path = BACKEND / case["path"]
        raw, method = extract.ask_model(client, prompt, path, case["declared"], extract.pdf_text(path))
        if raw is None:
            print(f"  {case['id']}: no answer ({client.last_error})", flush=True)
        else:
            doc_type = raw.get("document_type")
            fields = extract._clean_fields(doc_type, raw.get("fields")) if doc_type in extract.FIELDS else {}
            if raw.get("readable") is False:  # a prompt may let the model say it can't read the page
                fields = {}
            answers[case["sha256"]] = {"detected_type": doc_type, "fields": fields, "method": method, "raw": raw}
            print(f"  {case['id']}: {doc_type}", flush=True)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(answers, indent=1, ensure_ascii=False))
        time.sleep(pause)
    return answers


# ------------------------------------------------------------------ score

def _norm(value) -> str:
    return re.sub(r"\s+", " ", str(value)).strip().casefold()


def _alnum(value) -> str:
    return re.sub(r"[^0-9a-z]", "", str(value).casefold())


def compare_field(field: str, got, want) -> str:
    """exact, usable (same letters and digits, e.g. 'GB 447 1820 49' vs 'GB447182049') or wrong."""
    from app.extract import DATE_FIELDS, normalize_date

    if field in DATE_FIELDS:
        return "exact" if (normalize_date(got) or got) == (normalize_date(want) or want) else "wrong"
    if _norm(got) == _norm(want):
        return "exact"
    return "usable" if _alnum(got) == _alnum(want) else "wrong"


def score(cases: list[dict], answers: dict, label: str = "run") -> dict:
    """answers: sha256 -> {detected_type, fields}, as the app would use them. Keys may also be the app's
    cache keys ("<sha256>:<model>"), so the recorded answers in tests/fixtures can be scored directly."""
    answers = {key.split(":")[0]: value for key, value in answers.items()}
    t = Counter()
    results = []
    for case in cases:
        a = answers.get(case["sha256"])
        r = {"id": case["id"], "kind": case["kind"], "unreadable": case["unreadable"], "problems": []}
        results.append(r)
        if a is None:
            r["problems"].append("no answer")
            r["pass"] = False
            continue
        got = a.get("fields") or {}
        if case["unreadable"]:
            # Leaving fields out is right; reading the printed value is fine; anything else is a guess.
            t["left_empty"] += not got
            for field, value in got.items():
                want = case["expected_fields"].get(field)
                if want is None or compare_field(field, value, want) == "wrong":
                    t["guessed"] += 1
                    r["problems"].append(f"guessed {field}: {value!r} (printed {want!r})")
            r["pass"] = not r["problems"]
            continue
        if a.get("detected_type") == case["expected_type"]:
            t["type_ok"] += 1
        else:
            r["problems"].append(f"type: got {a.get('detected_type')}, want {case['expected_type']}")
        if case["expected_type"] == "invoice":
            got = {}
        for field, want in case["expected_fields"].items():
            if field not in got:
                t["missed"] += 1
                r["problems"].append(f"missed {field} ({want!r})")
                continue
            verdict = compare_field(field, got[field], want)
            t[verdict] += 1
            if verdict == "wrong":
                r["problems"].append(f"{field}: got {got[field]!r}, printed {want!r}")
            elif verdict == "usable":
                r["problems"].append(f"{field}: formatted differently ({got[field]!r} vs {want!r})")
        for field in got:
            if field not in case["expected_fields"]:
                t["invented"] += 1
                r["problems"].append(f"invented {field}: {got[field]!r}")
        r["pass"] = all("formatted differently" in p for p in r["problems"])  # a format difference still works

    readable = [c for c in cases if not c["unreadable"]]
    fields = sum(len(c["expected_fields"]) for c in readable)
    summary = {
        "label": label, "cases": len(cases), "answered": sum(c["sha256"] in answers for c in cases),
        "readable_cases": len(readable),
        "readable_passed": sum(r["pass"] for r in results if not r["unreadable"]),
        "type_accuracy": round(t["type_ok"] / max(1, len(readable)), 3),
        "fields_right": round((t["exact"] + t["usable"]) / max(1, fields), 3),
        "fields_exact": round(t["exact"] / max(1, fields), 3),
        "fields_wrong": t["wrong"], "fields_missed": t["missed"], "fields_invented": t["invented"],
        "unreadable_cases": len(cases) - len(readable), "unreadable_left_empty": t["left_empty"],
        "values_guessed": t["guessed"],
    }
    return {"summary": summary, "cases": results}


def print_report(report: dict) -> None:
    print(json.dumps(report["summary"]))
    for r in report["cases"]:
        if not r["pass"]:
            print(f"  FAIL {r['id']} [{r['kind']}]: " + "; ".join(r["problems"]))


def gate(new: dict, base: dict) -> list[str]:
    """Why `new` may not replace `base` (empty: it may)."""
    passed_before = {r["id"] for r in base["cases"] if r["pass"] and not r["unreadable"]}
    reasons = [f"now read wrong: {r['id']}: " + "; ".join(r["problems"])
               for r in new["cases"] if r["id"] in passed_before and not r["pass"]]
    if new["summary"]["values_guessed"] > base["summary"]["values_guessed"]:
        reasons.append(f"more values guessed on unreadable pages: {new['summary']['values_guessed']} "
                       f"(was {base['summary']['values_guessed']})")
    return reasons


def load() -> list[dict]:
    if not EVAL_SET.exists():
        raise SystemExit("no test set yet: python -m scripts.eval_extract build")
    return json.loads(EVAL_SET.read_text())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("build")
    p_run = sub.add_parser("run")
    p_run.add_argument("--prompt", type=Path, help="a file with the system prompt (default: the app's extract.SYSTEM)")
    p_run.add_argument("--out", type=Path, help="where to save answers (default: var/evals/<label>.json)")
    p_run.add_argument("--label", default=None)
    p_run.add_argument("--pause", type=float, default=4.0, help="seconds between requests (free-tier limits)")
    p_run.add_argument("--save-baseline", action="store_true", help="store this run's score as baseline.json")
    p_score = sub.add_parser("score")
    p_score.add_argument("answers", type=Path)
    p_cmp = sub.add_parser("compare")
    p_cmp.add_argument("new", type=Path, help="answers file of the changed prompt")
    p_cmp.add_argument("--base", type=Path, default=BASELINE, help="a score report or answers file")
    args = parser.parse_args(argv)

    if args.command == "build":
        build()
        return
    cases = load()
    if args.command == "run":
        from app import extract

        label = args.label or (args.prompt.stem if args.prompt else "app_prompt")
        prompt = args.prompt.read_text() if args.prompt else extract.SYSTEM
        out = args.out or RUNS / f"{label}.json"
        report = score(cases, run(prompt, out, args.pause), label)
        print_report(report)
        if args.save_baseline:
            BASELINE.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n")
            print(f"saved as {BASELINE.relative_to(BACKEND)}")
    elif args.command == "score":
        print_report(score(cases, json.loads(args.answers.read_text()), args.answers.stem))
    elif args.command == "compare":
        new = score(cases, json.loads(args.new.read_text()), args.new.stem)
        base = json.loads(args.base.read_text())
        if "summary" not in base:  # an answers file: score it too
            base = score(cases, base, args.base.stem)
        print("base:", json.dumps(base["summary"]))
        print("new: ", json.dumps(new["summary"]))
        reasons = gate(new, base)
        for reason in reasons:
            print("  BLOCKED", reason)
        print("gate: " + ("FAIL" if reasons else "pass"))
        sys.exit(1 if reasons else 0)


if __name__ == "__main__":
    main()
