"""A live site (VO_DEMO_USERS not 1) has no sample shortcuts: a sample run approves a vendor without outside checks."""

import logging

from app import verify


def test_sample_routes_work_with_demo_on(as_role):
    reviewer = as_role("reviewer")
    first = reviewer.post("/api/runs/sample/07_edge_wrong_document")
    assert first.status_code == 200
    assert reviewer.post(f"/api/runs/{first.json()['run_id']}/resubmit-sample").status_code in (200, 409)


def test_sample_routes_are_refused_with_demo_off(as_role, monkeypatch):
    reviewer = as_role("reviewer")
    first = reviewer.post("/api/runs/sample/07_edge_wrong_document").json()["run_id"]
    monkeypatch.delenv("VO_DEMO_USERS")
    assert reviewer.post("/api/runs/sample/01_happy_india").status_code == 404
    assert reviewer.post(f"/api/runs/{first}/resubmit-sample").status_code == 404


def test_a_staff_resubmit_of_a_sample_chain_is_refused_with_demo_off(as_role, monkeypatch):
    reviewer = as_role("reviewer")
    first = reviewer.post("/api/runs/sample/07_edge_wrong_document").json()["run_id"]
    from tests.test_permissions import _settle
    _settle()
    monkeypatch.delenv("VO_DEMO_USERS")
    response = reviewer.post(f"/api/runs/{first}/resubmit", data={"submission": "{}"})
    assert response.status_code == 404


def test_an_odd_verifiers_value_warns_at_start_up(caplog):
    from app import main

    import os
    os.environ["VO_VERIFIERS"] = "fkae"
    try:
        with caplog.at_level(logging.WARNING):
            main.warn_about_verifiers()
    finally:
        del os.environ["VO_VERIFIERS"]
    assert any("VO_VERIFIERS" in r.message and "fkae" in r.message for r in caplog.records)


def test_known_verifiers_values_do_not_warn(caplog, monkeypatch):
    from app import main

    for value in ("", "off", "live", "FAKE"):
        monkeypatch.setenv("VO_VERIFIERS", value)
        with caplog.at_level(logging.WARNING):
            main.warn_about_verifiers()
    assert not [r for r in caplog.records if "VO_VERIFIERS" in r.message]
