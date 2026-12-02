"""Rows stored before the app became India-only (ADR-0009) still open.

tests/fixtures/legacy_rows.json holds what the earlier app stored for a UK vendor (approved, with a bank-change
request by sort code), a German vendor waiting on itself, a German run waiting on a person, a rejected US run, a
half-filled UK form, and the reference lists those runs were checked against. They were made by running the
earlier app's UK, German and US samples, so they are exactly the shape old databases hold."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db, files

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "legacy_rows.json").read_text(encoding="utf-8"))
IDS = FIXTURE["ids"]
PASSWORD = "legacy-password-1"
LEGACY_RUNS = ["uk_first", "uk_approved", "de_pending", "de_review", "us_rejected"]


def _insert(c, table: str, row: dict) -> None:
    columns = list(row)
    c.execute(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
              tuple(row[k] for k in columns))


@pytest.fixture
def legacy():
    """Load the old rows into the fresh database. Account ids are given anew (the store numbers them), and every
    reference to an account follows."""
    c = db.conn()
    new_id = {}
    for user in FIXTURE["users"]:
        _insert(c, "users", {k: v for k, v in user.items() if k != "id"})
        new_id[user["id"]] = c.execute("SELECT id FROM users WHERE email = ?", (user["email"],)).fetchone()[0]
    for run in FIXTURE["runs"]:
        _insert(c, "runs", {**run, "owner_user_id": new_id.get(run["owner_user_id"])})
    for event in FIXTURE["events"]:
        _insert(c, "events", {k: v for k, v in event.items() if k != "id"})
    for doc in FIXTURE["documents"]:
        _insert(c, "documents", doc)
    for vendor in FIXTURE["vendors"]:
        _insert(c, "vendors", vendor)
    for change in FIXTURE["bank_changes"]:
        _insert(c, "bank_changes", {**change, "owner_user_id": new_id[change["owner_user_id"]]})
    for draft in FIXTURE["drafts"]:
        _insert(c, "drafts", {**draft, "user_id": new_id[draft["user_id"]]})
    for source, text in FIXTURE["snapshots"].items():
        data = text.encode("utf-8")
        key = files.put(data, f"registry/{source}", "csv")
        c.execute("INSERT INTO registry_snapshots (id, source, file_key, rows, first_seen) VALUES (?, ?, ?, ?, ?) "
                  "ON CONFLICT (id) DO NOTHING", (files.sha256(data), source, key, text.count("\n") - 1, db.now()))
    return new_id


def vendor_client(email: str) -> TestClient:
    from app.main import app

    client = TestClient(app)
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = response.json()["csrf"]
    return client


@pytest.fixture
def staff():
    from app.main import app

    return TestClient(app)  # signed in as the seeded admin (conftest)


@pytest.mark.parametrize("which", LEGACY_RUNS)
def test_an_old_run_opens_for_staff_with_its_country_and_bank(legacy, staff, which):
    run = staff.get(f"/api/runs/{IDS[which]}")
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["country"] in {"GB", "DE", "US"}
    assert body["submission"]["company"]["country"] == body["country"]
    bank = body["submission"]["bank"]
    assert bank.get("iban") or bank.get("sort_code") or bank.get("routing_number")
    assert body["result"]["checks"]


def test_old_runs_are_listed_on_the_dashboard(legacy, staff):
    listed = {r["id"]: r for r in staff.get("/api/runs").json()}
    for which in LEGACY_RUNS:
        assert IDS[which] in listed
    assert staff.get("/api/stats").status_code == 200


@pytest.mark.parametrize("which", ["uk_approved", "de_pending", "us_rejected"])
def test_an_old_run_is_rechecked_against_the_lists_it_saw(legacy, staff, which):
    found = staff.get(f"/api/runs/{IDS[which]}/recheck")
    assert found.status_code == 200, found.text
    assert found.json()["reproduced"] is True, found.json()


def test_an_old_vendor_is_listed_with_its_bank_masked(legacy, staff):
    vendors = {v["id"]: v for v in staff.get("/api/vendors").json()}
    old = vendors[FIXTURE["vendors"][0]["id"]]
    assert old["country"] == "GB"
    shown = json.dumps(old)
    assert "83310457" not in shown and "MRCB" not in shown  # the IBAN and account stay masked


def test_an_old_bank_change_opens_for_staff(legacy, staff):
    queue = {c["id"]: c for c in staff.get("/api/bank-changes").json()}
    assert IDS["uk_change"] in queue
    detail = staff.get(f"/api/bank-changes/{IDS['uk_change']}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["bank"]["sort_code"] == "99-47-84"
    assert detail.json()["checks"]


@pytest.mark.real_auth
def test_an_old_vendor_still_sees_its_runs_and_bank_change(legacy):
    vendor = vendor_client("legacy-uk@example.test")
    runs = vendor.get("/api/portal/runs")
    assert runs.status_code == 200 and [r["id"] for r in runs.json()] == [IDS["uk_approved"]]
    assert vendor.get(f"/api/portal/runs/{IDS['uk_approved']}").status_code == 200
    moved = vendor.get(f"/api/portal/runs/{IDS['uk_first']}").json()
    assert moved == {"moved_to": IDS["uk_approved"]}
    changes = vendor.get("/api/portal/bank-changes")
    assert changes.status_code == 200 and [c["id"] for c in changes.json()] == [IDS["uk_change"]]
    assert vendor.get(f"/api/portal/bank-changes/{IDS['uk_change']}").status_code == 200
    record = vendor.get("/api/portal/bank-record").json()
    assert record["approved"] is True and record["country"] == "GB"


@pytest.mark.real_auth
def test_an_old_pending_run_opens_for_its_vendor(legacy):
    vendor = vendor_client("legacy-de@example.test")
    run = vendor.get(f"/api/portal/runs/{IDS['de_pending']}")
    assert run.status_code == 200, run.text
    assert run.json()["country"] == "DE"


@pytest.mark.real_auth
def test_an_old_draft_opens(legacy):
    vendor = vendor_client("legacy-draft@example.test")
    draft = vendor.get("/api/portal/draft").json()
    assert draft["data"]["company"]["country"] == "GB"
    assert draft["data"]["bank"]["sort_code"] == "20-00-00"


def test_staff_can_still_decide_an_old_run_waiting_on_a_person(legacy, staff):
    decided = staff.post(f"/api/runs/{IDS['de_review']}/review",
                         json={"action": "approve", "note": "Read the scanned letter by hand; it matches."})
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "approved"
    vendor = db.conn().execute("SELECT country, bank_key FROM vendors WHERE run_id = ?", (IDS["de_review"],)).fetchone()
    assert vendor["country"] == "DE" and vendor["bank_key"].startswith("IBAN:DE")
