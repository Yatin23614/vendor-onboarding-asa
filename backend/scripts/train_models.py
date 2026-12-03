"""Trains every learned model and writes its card to backend/models/.

    python -m scripts.train_models            (from backend/; all models)
    python -m scripts.train_models risk       (one model: quality, forgery, names, risk, timing, pet, authenticity)

Each model is scored on data it never saw, and goes live only if it clears the bar written next to
it below. Otherwise its card says 'shadow' and the process runs without it.
"""

import csv
import datetime
import io
import math
import random
import sys
from pathlib import Path

from app import authenticity, ml, person_names, risk, scan
from app.ml import cards
from app.ml.logistic import fit_logistic, sigmoid
from app.ml.metrics import auc, brier, f1_threshold, fit_platt, platt
from scripts import make_samples

BACKEND = Path(__file__).resolve().parent.parent
DATA = BACKEND / "data"
SAMPLES = BACKEND / "samples"
TODAY = datetime.date.today().isoformat()

QUALITY_MIN_ACCURACY = 0.85
FORGERY_MIN_CATCH, FORGERY_MAX_FALSE_FLAGS = 0.8, 0.1
# LightGBM goes live only if it beats logistic regression's AUC in 90% of bootstrap resamples of the test
# months. With a few dozen problem cases a raw AUC gap is mostly luck; the simpler model wins ties.
RISK_MIN_BOOTSTRAP_WINS = 0.9
# The authenticity score (ADR-0012) goes live only if it separates held-out pages well AND it was tested on real,
# labelled documents. Synthetic pages are all we have, so it stays in shadow: a score that only ever saw our own
# fakes must not send real vendors' documents to a person.
AUTH_MIN_AUC, AUTH_MIN_CATCH, AUTH_MAX_FALSE_FLAGS = 0.9, 0.8, 0.05
AUTH_MIN_REAL_DOCUMENTS = 200
AUTH_TRAIN_PAGES, AUTH_TEST_PAGES = 36, 18
BOOTSTRAP_ROUNDS = 1000


def bootstrap_wins(challenger: list[float], incumbent: list[float], labels: list[bool]) -> float:
    rng = random.Random(3)
    n, wins = len(labels), 0
    for _ in range(BOOTSTRAP_ROUNDS):
        idx = [rng.randrange(n) for _ in range(n)]
        sample = [labels[i] for i in idx]
        if auc([challenger[i] for i in idx], sample) > auc([incumbent[i] for i in idx], sample):
            wins += 1
    return round(wins / BOOTSTRAP_ROUNDS, 3)


def text_pdfs() -> list[Path]:
    """Every born-digital sample document (they become 'genuine scans' for the image models)."""
    from app.extract import pdf_text

    return sorted(p for p in SAMPLES.glob("*/*.pdf") if pdf_text(p))


def split(paths: list[Path]) -> tuple[list[Path], list[Path]]:
    """Every third document is held out, so a model is tested on documents it never saw."""
    return [p for i, p in enumerate(paths) if i % 3], [p for i, p in enumerate(paths) if not i % 3]


# ------------------------------------------------------------------ scan quality

def quality_rows(paths: list[Path], rng: random.Random) -> list[tuple[dict, bool]]:
    """Each document twice: as a grainy scanner page (grey paper) and as a clean white page, the way a
    phone scanner app or a printed-to-PDF copy looks. Without the white pages the model took white
    paper itself for glare and set aside every clean page."""
    rows = []
    for p in paths:
        grainy = make_samples.scan_image(p.read_bytes(), angle=rng.choice([0, 0.8, 1.4, -1.1]))
        for image, spoiled in ((make_samples.jpeg_round_trip(grainy), scan.SPOILED),
                               (scan.page_image(p), scan.SPOILED_ON_WHITE)):
            rows.append((scan.image_features(image), False))
            rows += [(scan.image_features(scan.degrade(image, how)), False) for how in scan.KEPT]
            rows += [(scan.image_features(scan.degrade(image, how)), True) for how in spoiled]
    return rows


def train_quality():
    rng = random.Random(1)
    train, test = split(text_pdfs())
    train_rows = quality_rows(train, rng)
    model = scan.QualityModel.fit(train_rows)
    held = quality_rows(test, rng)
    right = sum((model.unreadable_chance(f) >= 0.5) == bad for f, bad in held)
    clean = [model.unreadable_chance(f) for f, bad in held if not bad]
    spoiled = [model.unreadable_chance(f) for f, bad in held if bad]
    accuracy = right / len(held)
    samples = {}
    for name in ("02_happy_india_scanned/bank_letter_scan.pdf", "08_edge_edited_scan/bank_letter_scan.pdf",
                 "09_edge_blurry_photo/cheque_photo.pdf"):
        p = SAMPLES / name
        samples[name] = round(model.unreadable_chance(scan.image_features(scan.page_image(p, scan.embedded_jpeg(p)))), 3)
    cards.save_card(cards.Card(
        name=scan.QUALITY_CARD, title="Scan quality", kind="logistic",
        status="live" if accuracy >= QUALITY_MIN_ACCURACY else "shadow",
        purpose="The chance a scanned document is too poor to read (blurry, dark, glare, cut off, tilted).",
        allowed_to="Ask the vendor for a clearer copy when nothing could be read from the scan; otherwise ask "
                   "a reviewer to check what was read. Never passes or fails a vendor.",
        trained_on=f"{len(train)} sample documents, each as a grainy scan and as a clean white page, kept "
                   f"readable 4 ways and spoiled 5-6 ways; "
                   f"tested on {len(test)} other documents",
        metrics={"held_out_accuracy": round(accuracy, 3), "held_out_rows": len(held),
                 "worst_clean_chance": round(max(clean), 3), "best_spoiled_chance": round(min(spoiled), 3),
                 "sample_scans": samples},
        params={**model.numbers(), "unreadable_chance_limit": 0.8, **scan.reference(train_rows)}, trained_at=TODAY))
    print(f"quality: held-out accuracy {accuracy:.3f}; samples {samples}")


# ------------------------------------------------------------------ editing (ELA)

def _jpeg(pdf: bytes) -> bytes:
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(pdf)
        f.flush()
        return scan.embedded_jpeg(Path(f.name))


def forgery_scores(paths: list[Path], rng: random.Random) -> list[tuple[float, bool]]:
    rows = []
    for p in paths:
        pdf = p.read_bytes()
        for angle in (0, 1.4):
            genuine = make_samples.image_pdf(make_samples.jpeg_round_trip(make_samples.scan_image(pdf, angle)))
            rows.append((scan.ela_score(_jpeg(genuine)), False))
        for row in rng.sample(range(4), 2):
            rows.append((scan.ela_score(_jpeg(make_samples.edited_scan(pdf, pdf, row))), True))
    return [(s, y) for s, y in rows if s is not None]


def train_forgery():
    rng = random.Random(2)
    train, test = split(text_pdfs())
    threshold, f1 = f1_threshold(forgery_scores(train, rng), steps=range(105, 400, 5), scale=100)
    held = forgery_scores(test, rng)
    caught = sum(s > threshold for s, y in held if y) / sum(y for _, y in held)
    false_flags = sum(s > threshold for s, y in held if not y) / sum(not y for _, y in held)
    samples = {}
    for name in ("02_happy_india_scanned/bank_letter_scan.pdf", "08_edge_edited_scan/bank_letter_scan.pdf"):
        samples[name] = scan.ela_score(scan.embedded_jpeg(SAMPLES / name))
    live = caught >= FORGERY_MIN_CATCH and false_flags <= FORGERY_MAX_FALSE_FLAGS
    cards.save_card(cards.Card(
        name=scan.FORGERY_CARD, title="Signs of editing (error-level analysis)", kind="threshold",
        status="live" if live else "shadow",
        purpose="Spots a piece pasted into a scanned document after it was scanned (e.g. a changed account number).",
        allowed_to="Ask a reviewer to look, with the suspicious area outlined. Never passes or fails a vendor.",
        trained_on=f"{len(train)} sample documents, each scanned genuinely and edited by pasting over a row; "
                   f"tested on {len(test)} other documents. Synthetic edits only: not yet tested on real forgeries.",
        metrics={"held_out_caught": round(caught, 3), "held_out_false_flags": round(false_flags, 3),
                 "train_f1": round(f1, 3), "held_out_rows": len(held), "sample_scans": samples},
        params={"threshold": threshold}, trained_at=TODAY))
    print(f"forgery: threshold {threshold}, caught {caught:.2f}, false flags {false_flags:.2f}; samples {samples}")


# ------------------------------------------------------------------ authenticity (ADR-0012)

def _authenticity_features(pdf: bytes) -> dict:
    import tempfile

    from app.extract import pdf_text

    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(pdf)
        f.flush()
        path = Path(f.name)
        jpeg = scan.embedded_jpeg(path)
        text = pdf_text(path)
        return authenticity.features(pdf, scan.page_image(path, jpeg), bool(text.strip()), jpeg)


def authenticity_rows(pages: int, seed: int) -> list[tuple[dict, bool, str]]:
    """Each synthetic page in every kind (make_samples.authenticity_variants): (features, not original, kind)."""
    rng = random.Random(seed)
    rows = []
    for _ in range(pages):
        for kind, pdf in make_samples.authenticity_variants(rng).items():
            rows.append((_authenticity_features(pdf), kind not in make_samples.GENUINE_KINDS, kind))
    return rows


def train_authenticity():
    train = authenticity_rows(AUTH_TRAIN_PAGES, seed=11)
    test = authenticity_rows(AUTH_TEST_PAGES, seed=12)  # other pages: other names, numbers, layouts and marks
    fitted = authenticity.Model.fit([(f, bad) for f, bad, _ in train]).numbers()
    numbers = {k: ({n: round(x, 5) for n, x in v.items()} if isinstance(v, dict) else round(v, 5)) for k, v in fitted.items()}
    model = authenticity.Model(**numbers)  # scored as served: on the rounded numbers the card keeps
    threshold, f1 = f1_threshold([(model.chance(f), bad) for f, bad, _ in train], steps=range(30, 96, 2))
    scores = [model.chance(f) for f, _, _ in test]
    labels = [bad for _, bad, _ in test]
    held_auc = auc(scores, labels)
    caught = sum(s >= threshold for s, y in zip(scores, labels) if y) / sum(labels)
    false_flags = sum(s >= threshold for s, y in zip(scores, labels) if not y) / sum(not y for y in labels)
    by_kind = {}
    for (f, bad, kind), s in zip(test, scores):
        by_kind.setdefault(kind, []).append(s >= threshold)
    flagged_share = {kind: round(sum(v) / len(v), 3) for kind, v in sorted(by_kind.items())}
    samples = {}
    for name in ("02_happy_india_scanned/bank_letter_scan.pdf", "08_edge_edited_scan/bank_letter_scan.pdf",
                 "09_edge_blurry_photo/cheque_photo.pdf", "01_happy_india/gst_certificate.pdf"):
        samples[name] = round(model.chance(_authenticity_features((SAMPLES / name).read_bytes())), 3)
    real_documents = 0  # labelled real documents scored so far: none yet
    clears = held_auc >= AUTH_MIN_AUC and caught >= AUTH_MIN_CATCH and false_flags <= AUTH_MAX_FALSE_FLAGS
    live = clears and real_documents >= AUTH_MIN_REAL_DOCUMENTS
    cards.save_card(cards.Card(
        name=authenticity.CARD, title="Document authenticity (learned score)", kind="logistic",
        status="live" if live else "shadow",
        purpose="The chance a document was made or touched by hand, a design editor or an image generator, from "
                "its grain, JPEG settings, compression spread, fonts, pen strokes and flat patches.",
        allowed_to="Ask a person to look at the document, and only once live. In shadow it is shown to staff on "
                   "the run page and changes nothing. Never passes or fails a vendor.",
        trained_on=f"{AUTH_TRAIN_PAGES} synthetic pages, each as an original PDF, a genuine scan, a remake in a "
                   f"design editor, a scan with a pasted-in value, a scan with pen marks and a smooth "
                   f"generator-like picture; tested on {AUTH_TEST_PAGES} other synthetic pages. No real documents: "
                   f"it stays in shadow until {AUTH_MIN_REAL_DOCUMENTS} labelled real ones clear the same bar.",
        metrics={"held_out_auc": round(held_auc, 3), "held_out_caught": round(caught, 3),
                 "held_out_false_flags": round(false_flags, 3), "train_f1": round(f1, 3),
                 "held_out_rows": len(test), "flagged_share_by_kind": flagged_share,
                 "real_documents": real_documents, "clears_synthetic_bar": clears, "sample_scans": samples},
        params={**numbers, "threshold": threshold,
                "bar": {"auc": AUTH_MIN_AUC, "caught": AUTH_MIN_CATCH, "false_flags": AUTH_MAX_FALSE_FLAGS,
                        "real_documents": AUTH_MIN_REAL_DOCUMENTS}},
        trained_at=TODAY))
    print(f"authenticity ({'live' if live else 'shadow'}): AUC {held_auc:.3f}, threshold {threshold}, caught "
          f"{caught:.2f}, false flags {false_flags:.2f}; by kind {flagged_share}; samples {samples}")


# ------------------------------------------------------------------ names

def train_names():
    with open(DATA / "name_pairs.csv", encoding="utf-8") as f:
        pairs = [(r["a"], r["b"], r["same"] == "1", r["kind"]) for r in csv.DictReader(f)]
    scored = [(person_names.name_similarity(a, b), same) for a, b, same, _ in pairs]
    threshold, f1 = f1_threshold(scored)
    cross = [(s >= threshold) == y for (s, y), p in zip(scored, pairs) if person_names.has_indic(p[0] + p[1])]
    # Below this, no true pair in the labelled data ever scored: safe to call a cross-script name 'different'.
    review_floor = math.floor(min(s for s, y in scored if y) * 100) / 100
    cards.save_card(cards.Card(
        name=person_names.CARD, title="Names across scripts", kind="threshold", status="live",
        purpose="Decides whether two people's names are the same person, across spellings and Indian scripts "
                "(\"मीरा अय्यर\" and \"Meera Iyer\").",
        allowed_to="Send a name written in another script to a reviewer when it could be the same person. A "
                   "match across scripts never passes on its own, and is only called different below the lowest "
                   "score any true pair got.",
        trained_on=f"{len(pairs)} labelled name pairs (Latin, Devanagari, Tamil, Bengali, Gurmukhi, Gujarati), "
                   "from udyam-digital",
        metrics={"f1": round(f1, 3), "pairs": len(pairs), "cross_script_accuracy": round(sum(cross) / len(cross), 3)},
        params={"threshold": threshold, "review_floor": review_floor}, trained_at=TODAY))
    print(f"names: threshold {threshold}, F1 {f1:.3f}, review floor {review_floor}")


# ------------------------------------------------------------------ risk score

def history() -> list[dict]:
    with open(DATA / "onboarding_history.csv", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def train_risk():
    rows = history()
    train = [r for r in rows if r["submitted_on"] < "2026-05-01"]
    calib = [r for r in rows if "2026-05-01" <= r["submitted_on"] < "2026-07-01"]
    test = [r for r in rows if r["submitted_on"] >= "2026-07-01"]
    y = lambda rs: [r["problem_found"] == "1" for r in rs]  # noqa: E731
    columns = sorted({k for r in rows for k in risk.features(r)})

    weights, bias = fit_logistic([(dict.fromkeys(risk.features(r), 1.0), float(r["problem_found"])) for r in train],
                                 l2=1.0, epochs=30, seed=0)
    lr = risk.LogisticRisk(weights, bias)
    candidates = {"logistic": (lr, {"weights": weights, "bias": bias})}

    if ml.available("lightgbm"):
        import lightgbm
        import numpy

        X = lambda rs: numpy.array([[1.0 if c in set(risk.features(r)) else 0.0 for c in columns] for r in rs])  # noqa: E731
        booster = lightgbm.train(
            {"objective": "binary", "learning_rate": 0.05, "num_leaves": 8, "min_data_in_leaf": 15,
             "lambda_l2": 1.0, "feature_fraction": 0.9, "bagging_fraction": 0.9, "bagging_freq": 1,
             "seed": 0, "deterministic": True, "verbose": -1},
            lightgbm.Dataset(X(train), label=numpy.array(y(train), dtype=float)), num_boost_round=150)
        model_file = "vendor_risk_lightgbm.txt"
        booster.save_model(str(cards.MODELS / model_file))
        candidates["lightgbm"] = (risk.GbmRisk(cards.MODELS / model_file, columns),
                                  {"model_file": model_file, "columns": columns})

    results = {}
    for name, (model, params) in candidates.items():
        a, b = fit_platt([model.raw(r) for r in calib], y(calib))
        scores = [platt(model.raw(r), a, b) for r in test]
        top = sorted(range(len(test)), key=lambda i: -scores[i])[: len(test) // 10]
        results[name] = {
            "params": {**params, "platt": [a, b]}, "scores": scores,
            "metrics": {"auc": round(auc(scores, y(test)), 3), "brier": round(brier(scores, y(test)), 4),
                        "top_decile_problem_rate": round(sum(y(test)[i] for i in top) / len(top), 3)},
        }
    winner = "logistic"
    if "lightgbm" in results:
        wins = bootstrap_wins(results["lightgbm"]["scores"], results["logistic"]["scores"], y(test))
        results["lightgbm"]["metrics"]["bootstrap_win_share"] = wins
        if wins >= RISK_MIN_BOOTSTRAP_WINS:
            winner = "lightgbm"
    base_rate = sum(y(test)) / len(test)
    ordered = sorted(results[winner]["scores"], reverse=True)
    bands = {"high": round(ordered[len(ordered) // 10], 4), "medium": round(ordered[len(ordered) * 3 // 10], 4)}
    learned = sorted(weights.items(), key=lambda kv: -kv[1])[:6]
    common = {"base_rate": round(base_rate, 3), "train_rows": len(train), "calibration_rows": len(calib),
              "test_rows": len(test), "compared": {k: v["metrics"] for k, v in results.items()}, "winner": winner}
    shares = risk.train_shares(train)
    quantiles = [round(ordered[int(i * (len(ordered) - 1) / 49)], 4) for i in range(50)]

    for name, result in results.items():
        is_live = name == winner
        cards.save_card(cards.Card(
            name=risk.CARD if is_live else risk.CHALLENGER_CARD,
            title="Vendor risk score" + ("" if is_live else " (challenger)"), kind=name,
            status="live" if is_live else "shadow",
            purpose="How likely a reviewer is to find a real problem with this vendor, from facts known at "
                    "submission. Orders the review queue and says where to look.",
            allowed_to="Rank and explain. Never changes a decision." if is_live else
                       "Nothing: scores every run in shadow so we can compare it with the live model.",
            trained_on=f"{len(train)} past onboardings (Jan 2025 - Apr 2026, synthetic), calibrated on May-Jun "
                       f"2026, tested on {len(test)} from Jul-Sep 2026",
            metrics={**result["metrics"], **common,
                     **({"strongest_signals": {k: round(v, 2) for k, v in learned}} if name == "logistic" else {})},
            params={**result["params"], "bands": bands, "train_shares": shares, "test_score_quantiles": quantiles},
            trained_at=TODAY))
    print(f"risk: winner {winner}; " + "; ".join(f"{k} {v['metrics']}" for k, v in results.items()))


# ------------------------------------------------------------------ follow-up timing

def train_timing():
    rows = history()

    def p90(column):
        values = sorted(float(r[column]) for r in rows if r[column])
        return values, math.ceil(values[int(len(values) * 0.9)])

    vendor, vendor_days = p90("days_to_vendor_reply")
    review, review_days = p90("days_to_review")
    cards.save_card(cards.Card(
        name="follow_up_timing", title="Follow-up timing", kind="percentile", status="live",
        purpose="How long to wait before chasing: 9 in 10 vendors send what we asked within this many days, "
                "and 9 in 10 reviews finish within this many days.",
        allowed_to="Set the follow-up date shown on pending vendors. Never changes a decision.",
        trained_on=f"{len(vendor)} vendor replies and {len(review)} reviews from past onboardings (synthetic)",
        metrics={"vendor_reply_median_days": vendor[len(vendor) // 2], "review_median_days": review[len(review) // 2]},
        params={"vendor_action": vendor_days, "internal_review": review_days}, trained_at=TODAY))
    print(f"timing: vendor {vendor_days} days, review {review_days} days")


# ------------------------------------------------------------------ Pip's problem spotter

SPOTTER_MIN_AUC = 0.85          # per step, on rows it never saw
SPOTTER_MAX_BEHIND_LOGISTIC = 0.01  # and no more than this far behind logistic regression on the same numbers
SPOTTER_HIDDEN, SPOTTER_SEED = 24, 5
SPOTTER_EPOCH_CHOICES, SPOTTER_VALIDATION = (8, 12), 500  # epochs are chosen on the last 500 training rows, never the test rows


def rounded(params: dict, places: int = 5) -> dict:
    """Weights to 5 places keep the card small. Scores are measured on the rounded weights, as served."""
    deep = lambda v: [deep(x) for x in v] if isinstance(v, list) and v and isinstance(v[0], list) else (  # noqa: E731
        [round(x, places) for x in v] if isinstance(v, list) and v and isinstance(v[0], float) else v)
    return {k: deep(v) for k, v in params.items()}


def train_pet_spotter():
    from app.ml.mlp import fit_mlp, mlp_predict
    from app.pet import spotter, steps
    from scripts import pet_data

    train_forms, test_forms = pet_data.spotter_rows(11, 4000, pet_data.TRAIN_BASES), pet_data.spotter_rows(12, 1000, pet_data.HELD_OUT_BASES)
    x_train = [{k: v for k, v in steps.all_features(f).items() if v} for f, _ in train_forms]
    x_test = [steps.all_features(f) for f, _ in test_forms]
    y_train = [[float(lab[s]) for s in steps.STEPS] for _, lab in train_forms]
    y_test = [[bool(lab[s]) for s in steps.STEPS] for _, lab in test_forms]

    def fit(rows, epochs):
        return rounded(fit_mlp(rows, steps.INPUTS, hidden=SPOTTER_HIDDEN, outputs=len(steps.STEPS), head="sigmoid",
                               epochs=epochs, seed=SPOTTER_SEED))

    rows = list(zip(x_train, y_train))
    fit_rows, check_rows = rows[:-SPOTTER_VALIDATION], rows[-SPOTTER_VALIDATION:]

    def validation_auc(epochs):
        p = fit(fit_rows, epochs)
        scored = [mlp_predict(p, x) for x, _ in check_rows]
        return sum(auc([s[i] for s in scored], [bool(y[i]) for _, y in check_rows]) for i in range(len(steps.STEPS)))

    epochs = max(SPOTTER_EPOCH_CHOICES, key=lambda e: (validation_auc(e), -e))
    params = fit(rows, epochs)
    net = [mlp_predict(params, x) for x in x_test]

    auc_net, auc_logistic, problem_rate = {}, {}, {}
    for i, step in enumerate(steps.STEPS):
        weights, bias = fit_logistic([(x, y[i]) for x, y in zip(x_train, y_train)], l2=1.0, epochs=15, seed=0)
        logistic = [sigmoid(bias + sum(weights.get(k, 0.0) * v for k, v in x.items())) for x in x_test]
        labels = [y[i] for y in y_test]
        auc_net[step] = round(auc([p[i] for p in net], labels), 3)
        auc_logistic[step] = round(auc(logistic, labels), 3)
        problem_rate[step] = {"train": round(sum(y[i] for y in y_train) / len(y_train), 3),
                              "test": round(sum(labels) / len(labels), 3)}
    live = all(auc_net[s] >= SPOTTER_MIN_AUC and auc_net[s] >= auc_logistic[s] - SPOTTER_MAX_BEHIND_LOGISTIC
               for s in steps.STEPS)
    cards.save_card(cards.Card(
        name=spotter.CARD, title="Problem spotter (Pip)", kind="mlp", status="live" if live else "shadow",
        purpose="A small network that reads raw signals from one step of the vendor form (lengths, digit and letter "
                "counts, which fields are filled, the vendor's own choices) and guesses whether the step will need a "
                "correction, so Pip can say so before the vendor sends. It is not shown to vendors as a number.",
        allowed_to="Make Pip say a step often needs a second look, only when the form rules have nothing to say about "
                   "that step. Never approves, rejects or decides, and never says why.",
        trained_on=f"{len(train_forms)} made-up forms, each one of {len(pet_data.TRAIN_BASES)} sample vendors changed at random (a field dropped, "
                   f"two digits swapped, a wrong check digit, a PAN typed as the GSTIN, an IFSC, IBAN, routing or account-number slip, "
                   f"another country's IBAN, a new account holder, a free "
                   f"email, a document left out, ...), tested on {len(test_forms)} forms built from {len(pet_data.HELD_OUT_BASES)} other sample "
                   f"vendors it never saw ({', '.join(pet_data.HELD_OUT_BASES)}); trained on {', '.join(pet_data.TRAIN_BASES)}. "
                   f"Inputs are raw signals, never a rule's answer. The label is whether the form rules, run on the form "
                   f"alone, find a problem with the step. How many forms have a problem is set by the weights in "
                   f"scripts/pet_data.py, so the problem rates are not real-world rates.",
        metrics={"held_out_auc": auc_net, "logistic_auc": auc_logistic, "worst_step_auc": min(auc_net.values()),
                 "worst_step_logistic_auc": min(auc_logistic.values()), "problem_rate": problem_rate,
                 "train_rows": len(train_forms), "held_out_rows": len(test_forms), "hidden_units": SPOTTER_HIDDEN, "epochs": epochs,
                 "inputs": len(steps.INPUTS), "held_out_bases": list(pet_data.HELD_OUT_BASES),
                 "train_bases": list(pet_data.TRAIN_BASES)},
        params={**params, "steps": list(steps.STEPS), "warn_at": 0.5}, trained_at=TODAY))
    print(f"pet spotter ({'live' if live else 'shadow'}): network {auc_net}; logistic {auc_logistic}")


ROUTER_HIDDEN, ROUTER_SEED = 32, 7
ROUTER_EPOCH_CHOICES, ROUTER_L2_CHOICES = (20, 40, 80), (1e-4, 1e-3)  # chosen on every 5th TRAIN line, never the test file
ROUTER_MIN_ACCURACY, ROUTER_MIN_MACRO_F1 = 0.85, 0.80


def _intent_rows(name: str) -> list[dict]:
    import json
    path = Path(__file__).resolve().parents[1] / "evals" / "pet" / name
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


NEAR_DUPLICATE_LOOSE, NEAR_DUPLICATE_CLOSE = 0.8, 0.9


def near_duplicates(train: list[dict], test: list[dict]) -> dict:
    """How many test lines look like a training line: each test line's best difflib similarity to any training
    line (lower case, spaces squeezed). `loose` counts those at 0.8 or more, `close` those above 0.9."""
    import difflib
    import re

    def norm(text):
        return re.sub(r"\s+", " ", text.lower().strip())

    seen = [norm(r["text"]) for r in train]
    best = [max((difflib.SequenceMatcher(None, norm(r["text"]), b).ratio() for b in seen), default=0.0) for r in test]
    return {"loose": sum(b >= NEAR_DUPLICATE_LOOSE for b in best), "close": sum(b > NEAR_DUPLICATE_CLOSE for b in best),
            "of": len(test)}


def _macro_f1(truth: list[str], guess: list[str], labels) -> tuple[float, dict]:
    per = {}
    for c in labels:
        tp = sum(t == c and g == c for t, g in zip(truth, guess))
        fp = sum(t != c and g == c for t, g in zip(truth, guess))
        fn = sum(t == c and g != c for t, g in zip(truth, guess))
        per[c] = round(2 * tp / (2 * tp + fp + fn), 3) if tp else 0.0
    return sum(per.values()) / len(per), per


def train_pet_router():
    from collections import Counter

    from app.ml.mlp import fit_mlp, mlp_predict
    from app.pet import router

    labels = router.INTENTS
    train, test = _intent_rows("intents_train.jsonl"), _intent_rows("intents_test.jsonl")

    def vec(r):
        return router.features(r["text"])

    def onehot(r):
        return [1.0 if r["intent"] == c else 0.0 for c in labels]

    def fit(rows, epochs, l2):
        return rounded(fit_mlp([(vec(r), onehot(r)) for r in rows], router.INPUTS, hidden=ROUTER_HIDDEN,
                               outputs=len(labels), head="softmax", epochs=epochs, seed=ROUTER_SEED, l2=l2))

    def guess(params, rows):
        out = []
        for r in rows:
            p = mlp_predict(params, vec(r))
            out.append(labels[max(range(len(labels)), key=lambda i: p[i])])
        return out

    check = [r for i, r in enumerate(train) if i % 5 == 0]
    fit_rows = [r for i, r in enumerate(train) if i % 5 != 0]

    def validation(choice):
        epochs, l2 = choice
        return sum(g == r["intent"] for g, r in zip(guess(fit(fit_rows, epochs, l2), check), check)) / len(check)

    choices = [(e, l) for e in ROUTER_EPOCH_CHOICES for l in ROUTER_L2_CHOICES]
    epochs, l2 = max(choices, key=lambda c: (validation(c), -c[0]))
    params = fit(train, epochs, l2)

    truth = [r["intent"] for r in test]
    got = guess(params, test)
    accuracy = round(sum(t == g for t, g in zip(truth, got)) / len(test), 3)
    macro, per_intent = _macro_f1(truth, got, labels)
    confusion = {t: {g: sum(a == t and b == g for a, b in zip(truth, got)) for g in labels} for t in labels}

    majority = Counter(r["intent"] for r in train).most_common(1)[0][0]
    majority_guess = [majority] * len(test)
    centroids = {c: {} for c in labels}
    for r in train:
        for k, v in vec(r).items():
            centroids[r["intent"]][k] = centroids[r["intent"]].get(k, 0.0) + v
    for c in labels:
        norm = sum(v * v for v in centroids[c].values()) ** 0.5 or 1.0
        centroids[c] = {k: v / norm for k, v in centroids[c].items()}
    centroid_guess = [max(labels, key=lambda c: sum(centroids[c].get(k, 0.0) * v for k, v in vec(r).items())) for r in test]
    centroid_macro, _ = _macro_f1(truth, centroid_guess, labels)
    majority_macro, _ = _macro_f1(truth, majority_guess, labels)

    live = accuracy >= ROUTER_MIN_ACCURACY and macro >= ROUTER_MIN_MACRO_F1
    dup = near_duplicates(train, test)
    close = "none" if not dup["close"] else str(dup["close"])
    cards.save_card(cards.Card(
        name=router.CARD, title="Question router (Pip)", kind="mlp", status="live" if live else "shadow",
        purpose="A small network that reads a vendor's question (English, Hindi in Latin letters, or a mix) and guesses "
                "which help page it is about, so Pip can look in the right page first. Questions it files under "
                "'other' (off-topic chat, other companies, why a check failed, approve me, prompt tricks, questions "
                "about Pip itself) are refused.",
        allowed_to="Choose which help page Pip searches first, or send a question to 'other'. Never answers, approves, "
                   "rejects or decides.",
        trained_on=f"{len(train)} hand-written made-up questions, including some that cross topics ({', '.join(f'{c}: {sum(r['intent'] == c for r in train)}' for c in labels)}), "
                   f"tested on {len(test)} questions (10 per intent) written separately, without sight of the training data "
                   f"or the help pages. A near-duplicate check found {dup['loose']} of {dup['of']} test lines loosely "
                   f"similar to a training line ({close} above {NEAR_DUPLICATE_CLOSE} similarity). The test file was never used to choose settings: epochs and "
                   f"weight decay were picked on every 5th training line. Both files are small and made up, so the "
                   f"scores say little about real vendors' wording.",
        metrics={"held_out_accuracy": accuracy, "macro_f1": round(macro, 3), "per_intent_f1": per_intent,
                 "confusion": confusion,
                 "baseline": {"majority_class": majority, "majority_accuracy": round(sum(t == majority for t in truth) / len(truth), 3),
                              "majority_macro_f1": round(majority_macro, 3),
                              "centroid_accuracy": round(sum(t == g for t, g in zip(truth, centroid_guess)) / len(truth), 3),
                              "centroid_macro_f1": round(centroid_macro, 3)},
                 "near_duplicates": dup, "train_rows": len(train), "held_out_rows": len(test), "hidden_units": ROUTER_HIDDEN, "epochs": epochs,
                 "l2": l2, "buckets": router.BUCKETS, "features": "word unigrams, word bigrams, character 3-grams (words padded with spaces)", "bar": {"accuracy": ROUTER_MIN_ACCURACY, "macro_f1": ROUTER_MIN_MACRO_F1}},
        params={**params, "intents": list(labels)}, trained_at=TODAY))
    print(f"pet router ({'live' if live else 'shadow'}): accuracy {accuracy}, macro-F1 {round(macro, 3)}; "
          f"centroid {round(sum(t == g for t, g in zip(truth, centroid_guess)) / len(truth), 3)}")


TRAINERS = {"quality": train_quality, "forgery": train_forgery, "names": train_names, "risk": train_risk,
            "timing": train_timing, "pet": lambda: (train_pet_spotter(), train_pet_router()),
            "authenticity": train_authenticity}


if __name__ == "__main__":
    for name in sys.argv[1:] or TRAINERS:
        TRAINERS[name]()
