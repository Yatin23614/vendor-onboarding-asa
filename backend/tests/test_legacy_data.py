"""Rows stored before the app became India-only (ADR-0009) still open, and since ADR-0011 (country-aware
onboarding) they can be corrected, and their bank changed, like any other run.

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
        data = text.encode("utf-8")  # exactly the bytes the run saw (csv writes \r\n line ends)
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


def test_an_old_pending_bank_change_can_be_approved_and_applied_again(legacy, staff):
    """ADR-0011: the UK is onboarded again, so an open request made for a UK vendor before ADR-0009 goes through
    the usual two people (review M2's refusal is gone). The old bank stays in use until it is applied."""
    change = IDS["uk_change"]
    vendor_id = FIXTURE["vendors"][0]["id"]
    key = lambda: db.conn().execute("SELECT bank_key FROM vendors WHERE id = ?", (vendor_id,)).fetchone()[0]
    assert key() == FIXTURE["vendors"][0]["bank_key"]
    approve = staff.post(f"/api/bank-changes/{change}/approve",
                         json={"called_vendor": True, "note": "Called the number on file."})
    assert approve.status_code == 200, approve.text
    status = lambda: db.conn().execute("SELECT status FROM bank_changes WHERE id = ?", (change,)).fetchone()[0]
    assert status() == "awaiting_second" and key() == FIXTURE["vendors"][0]["bank_key"]

    other = db.conn().execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()[0]
    db.conn().execute("UPDATE bank_changes SET first_by = ? WHERE id = ?", (other, change))  # a second person
    confirm = staff.post(f"/api/bank-changes/{change}/confirm")
    assert confirm.status_code == 200, confirm.text
    assert status() == "applied" and key() != FIXTURE["vendors"][0]["bank_key"]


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


# ------------------------------------------------------------------ new input follows the country (ADR-0011)

@pytest.mark.real_auth
def test_an_old_run_can_be_corrected_by_its_vendor(legacy):
    vendor = vendor_client("legacy-de@example.test")
    sent = vendor.post(f"/api/portal/runs/{IDS['de_pending']}/resubmit",
                       data={"submission": json.dumps({"tax": {"tax_id": "DE293577185"}})})
    assert sent.status_code == 201, sent.text
    assert db.conn().execute("SELECT COUNT(*) FROM runs").fetchone()[0] == len(FIXTURE["runs"]) + 1
    row = db.conn().execute("SELECT country, submission FROM runs WHERE id = ?", (sent.json()["run_id"],)).fetchone()
    assert row["country"] == "DE" and json.loads(row["submission"])["tax"]["tax_id"] == "DE293577185"


@pytest.mark.real_auth
def test_a_correction_cannot_change_the_country(legacy):
    vendor = vendor_client("legacy-de@example.test")
    sent = vendor.post(f"/api/portal/runs/{IDS['de_pending']}/resubmit",
                       data={"submission": json.dumps({"company": {"country": "GB"}})})
    assert sent.status_code == 422 and "can't be changed in a correction" in sent.json()["detail"]
    assert db.conn().execute("SELECT COUNT(*) FROM runs").fetchone()[0] == len(FIXTURE["runs"])


def test_staff_can_correct_an_old_run_too(legacy, staff):
    sent = staff.post(f"/api/runs/{IDS['de_pending']}/resubmit",
                      data={"submission": json.dumps({"tax": {"tax_id": "DE293577185"}})})
    assert sent.status_code == 200, sent.text


def test_the_sample_correction_of_an_old_run_of_another_country_is_a_plain_409(legacy, staff):
    """Review M3: sample 03 kept its folder name but is Indian now. An old German run of it gets a plain message,
    not a merge of German company details with Indian bank fields."""
    db.conn().execute("UPDATE runs SET source = 'sample:03_edge_personal_bank_account' WHERE id = ?",
                      (IDS["de_pending"],))
    sent = staff.post(f"/api/runs/{IDS['de_pending']}/resubmit-sample")
    assert sent.status_code == 409 and "another country" in sent.json()["detail"], sent.text
    assert db.conn().execute("SELECT COUNT(*) FROM runs").fetchone()[0] == len(FIXTURE["runs"])


@pytest.mark.real_auth
def test_an_old_uk_vendor_asks_for_a_bank_change_with_uk_fields_only(legacy):
    from scripts.make_samples import cheque_letter

    vendor = vendor_client("legacy-uk@example.test")
    db.conn().execute("UPDATE bank_changes SET status = 'rejected' WHERE id = ?", (IDS["uk_change"],))  # none open
    pdf = cheque_letter("Mersey Commercial Bank", "KESTREL FACILITY SERVICES LTD", "83310457", "-", "2026-11-01",
                        "Manchester")
    indian = {"account_holder": "Kestrel Facility Services Ltd", "account_number": "50200099887766",
              "ifsc": "SFHB0000456"}
    sent = vendor.post("/api/portal/bank-changes", data={"bank": json.dumps(indian)},
                       files={"bank_letter": ("letter.pdf", pdf, "application/pdf")})
    assert sent.status_code == 422, sent.text
    assert "An IFSC code is not used for a company registered in the United Kingdom" in sent.json()["detail"]
    uk = {"account_holder": "Kestrel Facility Services Ltd", "account_number": "83310457", "sort_code": "99-47-84"}
    sent = vendor.post("/api/portal/bank-changes", data={"bank": json.dumps(uk)},
                       files={"bank_letter": ("letter.pdf", pdf, "application/pdf")})
    assert sent.status_code == 201, sent.text
    assert db.conn().execute("SELECT COUNT(*) FROM bank_changes").fetchone()[0] == 2


@pytest.mark.parametrize("country", ["GB", "DE", "US"])
def test_a_new_submission_from_each_country_is_taken(staff, country):
    sent = staff.post("/api/runs", data={"submission": json.dumps({"company": {"legal_name": "Example Ltd",
                                                                                 "country": country}})})
    assert sent.status_code == 200, sent.text
    row = db.conn().execute("SELECT country, submission FROM runs WHERE id = ?", (sent.json()["run_id"],)).fetchone()
    assert row["country"] == country and json.loads(row["submission"])["company"]["address"]["country"] == country


@pytest.mark.parametrize("country", ["FR", "in", "XX"])
def test_a_country_we_dont_onboard_is_refused(staff, country):
    sent = staff.post("/api/runs", data={"submission": json.dumps({"company": {"legal_name": "Example Ltd",
                                                                                 "country": country}})})
    assert sent.status_code == 422, sent.text
    assert sent.json()["detail"][0]["loc"][-1] == "country"
    assert db.conn().execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


@pytest.mark.parametrize("country", ["DE", "GB"])
def test_a_registered_address_in_another_country_is_refused(staff, country):
    """Review M9: the address country follows the company country."""
    sent = staff.post("/api/runs", data={"submission": json.dumps({"company": {
        "legal_name": "Example Pvt Ltd", "address": {"city": "Pune", "country": country}}})})
    assert sent.status_code == 422, sent.text
    assert "must be in the country of registration (India)" in sent.json()["detail"][0]["msg"]
    assert db.conn().execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


def test_a_submission_without_a_country_is_indian(staff):
    sent = staff.post("/api/runs", data={"submission": json.dumps({"company": {"legal_name": "Example Pvt Ltd",
                                                                                 "country": None}})})
    assert sent.status_code == 200, sent.text
    row = db.conn().execute("SELECT country, submission FROM runs WHERE id = ?", (sent.json()["run_id"],)).fetchone()
    assert row["country"] == "IN" and json.loads(row["submission"])["company"]["country"] == "IN"
    assert json.loads(row["submission"])["company"]["address"]["country"] == "IN"


@pytest.mark.real_auth
def test_a_draft_follows_its_country(legacy):
    vendor = vendor_client("legacy-draft@example.test")
    saved = vendor.put("/api/portal/draft", json={"data": {"company": {"country": "GB"},
                                                           "bank": {"sort_code": "20-00-00"}}})
    assert saved.status_code == 200, saved.text
    assert vendor.get("/api/portal/draft").json()["data"]["bank"]["sort_code"] == "20-00-00"
    refused = vendor.put("/api/portal/draft", json={"data": {"company": {"legal_name": "Nordwerk Software Pvt Ltd"},
                                                             "bank": {"sort_code": "20-00-00", "ifsc": "SFHB0000123"}}})
    assert refused.status_code == 422  # an Indian draft (no country) with a UK sort code
    assert vendor.get("/api/portal/draft").json()["data"]["company"]["country"] == "GB"  # untouched


@pytest.mark.parametrize("tax_id, country, result", [
    ("GB123456782", "GB", "review"),    # well formed, not in the registry: a person looks
    ("GB123456783", "GB", "skipped"),   # wrong check digits: never looked up
    ("DE135792460", "DE", "review"), ("DE135792461", "DE", "skipped"),
    ("12-3456789", "US", "review"), ("07-3456789", "US", "skipped"),
    ("GB284917518", "GB", "failed"),    # in the registry under another name (sample 11's Kestrel, since ADR-0011)
    ("24AAKCV5512Q1ZT", None, "skipped"),  # review M1: a run stored with no country had no format rule
    ("24AAKCV5512Q1ZT", "", "skipped"), ("24AAKCV5512Q1ZT", "IN", "review"),
])
def test_the_registry_rule_still_reads_an_old_runs_tax_id_as_it_did(tax_id, country, result):
    from app import checks

    ctx = checks.Ctx(sub={"company": {"legal_name": "Old Vendor Ltd", "country": country}, "tax": {"tax_id": tax_id}},
                     docs={}, conn=db.conn())
    rows = {r["id"]: r for r in checks.check_registry(ctx)}
    assert rows["tax_registry"]["result"] == result
