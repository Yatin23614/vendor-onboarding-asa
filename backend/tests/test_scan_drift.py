"""Drift tracking for the scan-quality model: are live scans like the pages it learned from?"""

from fastapi.testclient import TestClient

from app import pipeline, samples, scan
from app.main import _submission, app
from app.ml import cards


def params():
    return cards.load_card(scan.QUALITY_CARD).params


def like_training(chance=0.05, **changes):
    ranges = params()["feature_ranges"]
    features = {k: (low + high) / 2 for k, (low, high) in ranges.items()}  # the middle of every range
    return {"features": {**features, **changes}, "unreadable_chance": chance}


def test_the_card_keeps_the_range_of_every_measurement():
    ranges = params()["feature_ranges"]
    assert set(ranges) == set(scan.FEATURES) and all(low < high for low, high in ranges.values())


def test_scans_like_the_training_pages_are_stable():
    report = scan.drift_report(params(), [like_training() for _ in range(40)], 0.8)
    assert report["label"] == "stable" and report["outside_training"] == {} and report["set_aside_share"] == 0


def test_pages_unlike_any_training_page_say_retrain():
    """The glare bug, as drift would have shown it: white paper measured as glare on every clean page."""
    live = [like_training(glare_share=0.9, chance=0.99) for _ in range(35)] + [like_training() for _ in range(5)]
    report = scan.drift_report(params(), live, 0.8)
    assert report["label"] == "retrain"
    assert report["outside_training"] == {"washed out by glare": 0.875}


def test_many_scans_set_aside_says_watch():
    live = [like_training(chance=0.95) for _ in range(12)] + [like_training() for _ in range(28)]
    assert scan.drift_report(params(), live, 0.8)["label"] == "watch"  # 30% set aside


def test_too_few_scans_to_judge():
    assert scan.drift_report(params(), [like_training(glare_share=0.9)] * 10, 0.8)["label"] == "not enough data"


def test_a_scanned_document_in_a_run_is_counted_on_the_models_page():
    data, files = samples.load("02_happy_germany_scanned")
    pipeline.create_run(_submission(data), files, source="t", background=False)
    card = next(m for m in TestClient(app).get("/api/models").json() if m["name"] == scan.QUALITY_CARD)
    assert card["drift"]["rows"] == 1 and card["drift"]["unit"] == "scans"
    assert card["drift"]["label"] == "not enough data"
