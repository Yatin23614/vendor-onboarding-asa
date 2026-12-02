import pytest

from app.ml import cards
from app.pet import router

BAR_ACCURACY, BAR_MACRO_F1 = 0.85, 0.80


def test_router_card_meets_bar_or_is_shadow():
    card = cards.load_card(router.CARD)
    assert card is not None and card.kind == "mlp"
    m = card.metrics
    assert set(m["confusion"]) == set(router.INTENTS)
    assert "majority_accuracy" in m["baseline"] and "centroid_accuracy" in m["baseline"]
    passes = m["held_out_accuracy"] >= BAR_ACCURACY and m["macro_f1"] >= BAR_MACRO_F1
    assert card.status == ("live" if passes else "shadow")
    if card.status == "shadow":
        assert router.route("my IFSC keeps failing") is None


def test_route_examples():
    if cards.live(router.CARD) is None:
        pytest.skip("router card is shadow, route() returns None")
    assert router.route("my IFSC keeps failing")[0] == "bank-details"
    assert router.route("how long until I hear back")[0] == "after-you-send"


def test_features_are_stable():
    a = router.features("My IBAN keeps failing, why?")
    assert a == router.features("My IBAN keeps failing, why?")
    assert a == router.features("my iban keeps FAILING why")
    assert all(0 <= int(k) < router.BUCKETS for k in a)
    assert abs(sum(v * v for v in a.values()) - 1.0) < 1e-9
    assert router.features("") == {}
    assert router.BUCKETS == 2048
    # character 3-grams: a typo still shares most buckets with the right spelling
    close = router.features("gst number")
    typo = router.features("gts number")
    other = router.features("password reset")
    dot = lambda a, b: sum(v * b.get(k, 0.0) for k, v in a.items())
    assert dot(close, typo) > dot(close, other)


def test_committed_card_reproduces_on_the_test_file():
    import json
    from pathlib import Path

    card = cards.load_card(router.CARD)
    path = Path(__file__).resolve().parents[1] / "evals" / "pet" / "intents_test.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    from app.ml.mlp import mlp_predict

    right = 0
    for r in rows:
        p = mlp_predict(card.params, router.features(r["text"]))
        right += router.INTENTS[max(range(len(p)), key=lambda i: p[i])] == r["intent"]
    assert len(rows) == card.metrics["held_out_rows"]
    assert round(right / len(rows), 3) == card.metrics["held_out_accuracy"]


def test_near_duplicate_figures_are_computed_not_typed():
    from scripts import train_models

    train = [{"text": "what is a gstin"}, {"text": "how do i upload my bank letter"}]
    test = [{"text": "what is a gstin?"}, {"text": "how do i upload my bank letters"}, {"text": "tell me a joke"}]
    assert train_models.near_duplicates(train, test) == {"loose": 2, "close": 2, "of": 3}
    assert train_models.near_duplicates(train, [{"text": "nothing alike at all here"}]) == {"loose": 0, "close": 0, "of": 1}
    card = cards.load_card("pet_intent_router")
    figures = card.metrics["near_duplicates"]
    assert f"found {figures['loose']} of {figures['of']} test lines" in card.trained_on
