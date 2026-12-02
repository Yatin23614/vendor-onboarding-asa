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


def test_demo_mode_logs_a_loud_warning_at_start_up(caplog, monkeypatch):
    from app import auth

    monkeypatch.setenv("VO_DEMO_USERS", "1")
    with caplog.at_level(logging.WARNING):
        auth.warn_about_demo_accounts()
    assert any("DEMO MODE IS ON" in r.message for r in caplog.records)
    caplog.clear()
    monkeypatch.delenv("VO_DEMO_USERS")
    with caplog.at_level(logging.WARNING):
        auth.warn_about_demo_accounts()
    assert not any("DEMO MODE IS ON" in r.message for r in caplog.records)


def test_docker_compose_defaults_to_demo_off_and_secure_cookies():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / "docker-compose.yml").read_text()
    assert "VO_DEMO_USERS: ${VO_DEMO_USERS:-0}" in text
    assert "VO_COOKIE_SECURE: ${VO_COOKIE_SECURE:-1}" in text


def test_the_sample_list_is_404_with_demo_off(as_role, monkeypatch):
    viewer = as_role("viewer")
    assert viewer.get("/api/samples").status_code == 200
    monkeypatch.delenv("VO_DEMO_USERS")
    assert viewer.get("/api/samples").status_code == 404


def test_a_sample_run_cannot_be_approved_once_demo_mode_is_off(as_role, monkeypatch):
    from app import db
    from app.main import SAMPLE_NOT_APPROVED
    from tests.test_permissions import _settle

    reviewer = as_role("reviewer")
    run_id = reviewer.post("/api/runs/sample/09_edge_blurry_photo").json()["run_id"]
    _settle()
    # Waiting on review, as a run started in demo mode might be when the site goes live on the same database.
    db.conn().execute("UPDATE runs SET pending_kind = 'internal_review' WHERE id = ?", (run_id,))
    vendors = db.conn().execute("SELECT COUNT(*) FROM vendors").fetchone()[0]
    monkeypatch.delenv("VO_DEMO_USERS")
    refused = reviewer.post(f"/api/runs/{run_id}/review", json={"action": "approve", "note": "looks fine"})
    assert refused.status_code == 409 and refused.json()["detail"] == SAMPLE_NOT_APPROVED
    assert db.conn().execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()[0] == "pending"
    assert db.conn().execute("SELECT COUNT(*) FROM vendors").fetchone()[0] == vendors
    # Rejecting it is still allowed: it closes the sample run and creates nothing.
    assert reviewer.post(f"/api/runs/{run_id}/review", json={"action": "reject", "note": "sample"}).status_code == 200
