import json
import re
from pathlib import Path

import pytest

from app import checks, db, ids, names, registry, risk
from app.ml import cards
from app.pet import api as pet_api
from app.pet import guard, spotter, steps
from scripts import pet_data, train_models

BANNED = guard.BANNED  # the one shared list
SAMPLES = Path(__file__).resolve().parent.parent / "samples"


@pytest.fixture(autouse=True)
def fresh_limits():
    pet_api._calls.clear()
    yield
    pet_api._calls.clear()


def sample(name: str = "01_happy_india") -> dict:
    form = json.loads((SAMPLES / name / "submission.json").read_text())
    form["documents"] = sorted(form["documents"])
    return form


def bad_gstin(good: str) -> str:
    wrong = next(c for c in ids.ALPHABET if c != good[-1])
    return good[:-1] + wrong


def test_rule_hints_tax_check_digit():
    form = sample()
    assert steps.rule_hints("tax", form) == []
    form["tax"]["tax_id"] = bad_gstin(form["tax"]["tax_id"])
    hints = steps.rule_hints("tax", form)
    assert [h["field"] for h in hints] == ["tax.tax_id"]
    assert "check digit" in hints[0]["text"] or "typing mistake" in hints[0]["text"]
    assert steps.step_problems(form)["tax"] is True


def test_hint_on_empty_form(as_role):
    client = as_role("vendor")
    for step in steps.STEPS:
        response = client.post("/api/pet/hint", json={"step": step, "form": {}})
        assert response.status_code == 200, (step, response.text)
        body = response.json()
        assert body["mood"] == "idle"
        assert "chance" not in body
        assert body["hints"], step  # every step has something required
        assert all(h["source"] == "rule" for h in body["hints"])
    fields = {h["field"] for h in client.post("/api/pet/hint", json={"step": "company", "form": {}}).json()["hints"]}
    assert {"company.legal_name", "category"} <= fields
    assert "company.country" in fields  # the country comes first (ADR-0011): the form always sends one


def test_hint_mood_follows_the_hints(as_role):
    client = as_role("vendor")
    form = sample()
    happy = client.post("/api/pet/hint", json={"step": "tax", "form": form}).json()
    assert (happy["mood"], happy["hints"]) == ("happy", [])
    form["tax"]["tax_id"] = bad_gstin(form["tax"]["tax_id"])
    worried = client.post("/api/pet/hint", json={"step": "tax", "form": form}).json()
    assert worried["mood"] == "worried" and worried["hints"][0]["field"] == "tax.tax_id"


def test_hint_never_touches_stored_data(api, monkeypatch):
    from app import auth
    from app.main import app

    # Signing in reads the database, so the signed-in vendor is given directly; from there on it is off limits.
    monkeypatch.setitem(app.dependency_overrides, auth.current_user,
                        lambda: {"id": 7, "email": "v@example.test", "role": "vendor"})
    client = api

    def boom(*args, **kwargs):
        raise AssertionError("a hint must not read stored data")

    for module, names in ((registry, ("lookup_tax_id", "screen_sanctions", "vendors_with_tax_id", "vendors_with_bank")),
                          (risk, ("score", "features"))):
        for name in names:
            if hasattr(module, name):
                monkeypatch.setattr(module, name, boom)
    monkeypatch.setattr(db, "conn", boom)
    form = sample("03_edge_personal_bank_account")
    for step in steps.STEPS:
        response = client.post("/api/pet/hint", json={"step": step, "form": form})
        assert response.status_code == 200, (step, response.text)


def test_hint_text_has_no_banned_words():
    seen = set()
    for form, _ in pet_data.spotter_rows(5, 300):
        for step in steps.STEPS:
            for hint in steps.rule_hints(step, form):
                assert not BANNED.search(hint["text"]), hint["text"]
                seen.add(hint["text"])
    assert any("account holder" in t for t in seen) and len(seen) > 20
    assert not BANNED.search(pet_api.MODEL_HINT) and not BANNED.search(pet_api.BREAK)


def test_spotter_card_meets_bar_or_is_shadow(tmp_path, monkeypatch):
    monkeypatch.setattr(cards, "MODELS", tmp_path)
    train_models.train_pet_spotter()
    card = cards.load_card(spotter.CARD)
    assert card.kind == "mlp" and set(card.metrics["held_out_auc"]) == set(steps.STEPS)
    assert set(card.metrics["logistic_auc"]) == set(steps.STEPS)
    if card.status == "live":
        for step in steps.STEPS:
            assert card.metrics["held_out_auc"][step] >= 0.85
            assert card.metrics["held_out_auc"][step] >= card.metrics["logistic_auc"][step] - 0.01
        assert spotter.chance("tax", sample()) is not None
    else:
        assert card.status == "shadow" and spotter.chance("tax", sample()) is None


def test_the_committed_card_status_matches_the_bar():
    card = cards.load_card(spotter.CARD)
    assert card is not None and card.kind == "mlp"
    assert card.params["inputs"] == steps.INPUTS  # the card and the code agree on the numbers
    auc, logistic = card.metrics["held_out_auc"], card.metrics["logistic_auc"]
    passes = all(auc[s] >= train_models.SPOTTER_MIN_AUC and auc[s] >= logistic[s] - train_models.SPOTTER_MAX_BEHIND_LOGISTIC
                 for s in steps.STEPS)
    assert card.status == ("live" if passes else "shadow")
    assert (spotter.chance("tax", sample()) is not None) == passes
    assert set(card.metrics["held_out_bases"]) == set(pet_data.HELD_OUT_BASES)


def test_the_answer_has_no_chance_and_the_model_only_speaks_when_the_rules_do_not(as_role, monkeypatch):
    client = as_role("vendor")
    monkeypatch.setattr(spotter, "chance", lambda step, form: 0.9)
    form = sample()
    clean = client.post("/api/pet/hint", json={"step": "tax", "form": form}).json()
    assert set(clean) == {"mood", "hints"}
    assert [(h["source"], h["text"]) for h in clean["hints"]] == [("model", pet_api.MODEL_HINT)]
    form["tax"]["tax_id"] = bad_gstin(form["tax"]["tax_id"])
    flagged = client.post("/api/pet/hint", json={"step": "tax", "form": form}).json()
    assert flagged["hints"] and all(h["source"] == "rule" for h in flagged["hints"])
    monkeypatch.setattr(spotter, "chance", lambda step, form: 0.49)
    assert client.post("/api/pet/hint", json={"step": "tax", "form": sample()}).json()["hints"] == []


def test_features_use_no_rule_or_validator(monkeypatch):
    forms = [f for f, _ in pet_data.spotter_rows(3, 60)] + [sample(n.name) for n in sorted(SAMPLES.iterdir())]  # labels use the rules
    def boom(*args, **kwargs):
        raise AssertionError("a feature must be a raw signal, not a rule's answer")

    for name in dir(ids):
        if name.startswith("validate_") or name in ("detect_other_id", "gstin_check_char"):
            monkeypatch.setattr(ids, name, boom)
    for name in ("required_fields", "required_documents"):
        monkeypatch.setattr(checks, name, boom)
    for name in ("compare", "looks_like_person", "split_form", "similarity"):
        monkeypatch.setattr(names, name, boom)
    for form in forms:
        assert len(steps.all_features(form)) == len(steps.INPUTS)
        for step in steps.STEPS:
            steps.step_features(step, form)


def test_train_and_test_bases_are_disjoint_and_cover_the_samples():
    train, held = set(pet_data.TRAIN_BASES), set(pet_data.HELD_OUT_BASES)
    assert not train & held and len(train) == 10 and len(held) == 4
    # Scenario 15 (ADR-0012) is a clean Indian form whose only problem is in its file's signature, which Pip never
    # sees: it adds nothing to the problem spotter, whose bases were fixed before it, so it is not one of them.
    assert train | held == {p.parent.name for p in SAMPLES.glob("*/submission.json")} - {
        "15_edge_signed_certificate_changed"}
    countries = {json.loads((SAMPLES / n / "submission.json").read_text())["company"]["country"] for n in train | held}
    assert countries == {"IN", "US", "GB", "DE"}
    held_countries = {json.loads((SAMPLES / n / "submission.json").read_text())["company"]["country"] for n in held}
    assert held_countries - {"IN"}, "the held-out forms include a vendor outside India"
    # rows of each split come only from their own bases
    for bases in (pet_data.TRAIN_BASES, pet_data.HELD_OUT_BASES):
        legal = {pet_data.base_forms((b,))[0]["company"]["legal_name"] for b in bases}
        assert len(legal) == len(bases)
    held_names = {pet_data.base_forms((b,))[0]["company"]["legal_name"] for b in held}
    assert all("Nilgiri" not in n and "Brightline" not in n for n in held_names)


def test_features_are_fixed_and_sorted_and_small():
    form = sample()
    for step in steps.STEPS:
        features = steps.step_features(step, form)
        assert list(features) == steps.FEATURES[step] == sorted(steps.FEATURES[step])
        assert len(features) <= 30 and all(isinstance(v, float) for v in features.values())
    assert list(steps.all_features(form)) == steps.INPUTS == sorted(steps.INPUTS)
    reordered = json.loads(json.dumps(form, sort_keys=True))
    assert steps.all_features(reordered) == steps.all_features(form)


def test_spotter_rows_are_repeatable_and_balanced():
    a, b = pet_data.spotter_rows(7, 200), pet_data.spotter_rows(7, 200)
    assert a == b and a != pet_data.spotter_rows(8, 200)
    rows = pet_data.spotter_rows(12, 1000, pet_data.HELD_OUT_BASES)
    for step in steps.STEPS:
        rate = sum(labels[step] for _, labels in rows) / len(rows)
        assert 0.2 <= rate <= 0.65, (step, rate)
    # documents are names only
    assert all(isinstance(form["documents"], list) and all(isinstance(d, str) for d in form["documents"])
               for form, _ in rows)


def test_a_holder_problem_needs_the_legal_name_and_entity_type():
    form = sample()
    form["bank"]["account_holder"] = "Anita Rao"
    assert steps.step_problems(form)["bank"] is True
    assert steps.rule_hints("bank", form)[0]["text"] == steps.HOLDER_HINT
    form["company"]["entity_type"] = "sole_proprietor"
    form["company"]["legal_name"] = "Anita Rao"  # a proprietor banking in their own name is normal
    assert steps.step_problems(form)["bank"] is False


def test_documents_needed_depend_on_entity_and_spend():
    form = sample("02_happy_india_scanned")
    assert steps.step_problems(form)["documents"] is False
    form["annual_spend_usd"] = 400_000  # now insurance is needed
    hints = steps.rule_hints("documents", form)
    assert len(hints) == 1 and "insurance" in hints[0]["text"].lower()
    form["documents"] = []
    assert len(steps.rule_hints("documents", form)) == 4  # tax, incorporation, bank letter, insurance


def test_hint_survives_odd_forms(as_role):
    client = as_role("vendor")
    odd = {"company": "not a dict", "tax": {"tax_id": 12345, "pan": ["x"]}, "bank": None, "contact": {"email": {"a": 1}},
           "documents": {"tax_certificate": "a.pdf", "../etc": "b", "bank_letter": 5}, "annual_spend_usd": "n/a",
           "extra": {"deep": [1, 2, 3]}}
    for step in steps.STEPS:
        assert client.post("/api/pet/hint", json={"step": step, "form": odd}).status_code == 200


def test_hint_request_limits(as_role):
    client = as_role("vendor")
    assert client.post("/api/pet/hint", json={"step": "payroll", "form": {}}).status_code == 422
    assert client.post("/api/pet/hint", json={"form": {}}).status_code == 422
    assert client.post("/api/pet/hint", json={"step": "tax", "form": []}).status_code == 422
    assert client.post("/api/pet/hint", content=b"not json", headers={"content-type": "application/json"}).status_code == 422
    big = {"company": {"legal_name": "x" * 40_000}}
    assert client.post("/api/pet/hint", json={"step": "company", "form": big}).status_code in (413, 422)
    just_over = {"company": {"legal_name": "x" * 33_000}}
    assert client.post("/api/pet/hint", json={"step": "company", "form": just_over}).status_code in (413, 422)
    huge = {"x": "y" * 2_000_000}
    assert client.post("/api/pet/hint", json={"step": "company", "form": huge}).status_code == 413
    ok = {"company": {"legal_name": "x" * 300}}
    assert client.post("/api/pet/hint", json={"step": "company", "form": ok}).status_code == 200


def test_hint_rate_limit_is_per_account_per_minute(as_role, frozen_clock):
    vendor, staff = as_role("vendor"), as_role("viewer")
    for _ in range(120):
        assert vendor.post("/api/pet/hint", json={"step": "tax", "form": {}}).status_code == 200
    blocked = vendor.post("/api/pet/hint", json={"step": "tax", "form": {}})
    assert blocked.status_code == 429
    assert blocked.json()["detail"] == "Pip needs a short break. Try again in a few minutes."
    assert staff.post("/api/pet/hint", json={"step": "tax", "form": {}}).status_code == 200  # another account
    frozen_clock.advance(seconds=61)
    assert vendor.post("/api/pet/hint", json={"step": "tax", "form": {}}).status_code == 200


def test_hint_needs_the_csrf_header(as_role):
    client = as_role("vendor")
    token = client.headers.pop("X-CSRF-Token")
    assert client.post("/api/pet/hint", json={"step": "tax", "form": {}}).status_code == 403
    client.headers["X-CSRF-Token"] = token
    assert client.post("/api/pet/hint", json={"step": "tax", "form": {}}).status_code == 200


def test_the_models_page_lists_the_spotter(as_role):
    cards_listed = {c["name"]: c for c in as_role("viewer").get("/api/models").json()}
    entry = cards_listed[spotter.CARD]
    assert entry["kind"] == "mlp" and "params" not in entry and "held_out_auc" in entry["metrics"]
