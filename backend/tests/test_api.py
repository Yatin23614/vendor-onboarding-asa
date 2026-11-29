import json
import time

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def wait(run_id: str) -> dict:
    for _ in range(200):
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] != "running":
            return run
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_samples_are_listed_in_order():
    names = [s["name"] for s in client.get("/api/samples").json()]
    assert names[0] == "01_happy_india" and len(names) == 7


def test_sample_run_detail_list_and_stats():
    run_id = client.post("/api/runs/sample/01_happy_india").json()["run_id"]
    run = wait(run_id)
    assert run["status"] == "approved"
    assert [s["id"] for s in run["stages"]][0] == "intake"
    assert run["outbox"][0]["subject"].startswith("You're set up")
    assert any(a["action"] == "vendor_created" for a in run["audit"])
    assert client.get("/api/runs").json()[0]["id"] == run_id
    stats = client.get("/api/stats").json()
    assert stats["by_status"]["approved"] == 1


def test_events_stream_ends_with_complete():
    run_id = client.post("/api/runs/sample/06_edge_shared_bank_account").json()["run_id"]
    wait(run_id)
    with client.stream("GET", f"/api/runs/{run_id}/events") as response:
        payloads = [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]
    assert payloads[-1]["stage"] == "complete" and payloads[-1]["summary"] == "rejected"


def test_reviewer_can_approve_internal_review():
    run_id = client.post("/api/runs/sample/02_happy_germany_scanned").json()["run_id"]
    assert wait(run_id)["pending_kind"] == "internal_review"
    response = client.post(f"/api/runs/{run_id}/review",
                           json={"action": "approve", "reviewer": "Asha (Procurement)", "note": "Read scan by hand; matches."})
    run = response.json()
    assert run["status"] == "approved" and run["result"]["decision"]["vendor_id"].startswith("V-")
    assert client.post(f"/api/runs/{run_id}/review",
                       json={"action": "approve", "reviewer": "x", "note": "again"}).status_code == 409


def test_resubmission_links_attempts():
    first = client.post("/api/runs/sample/07_edge_wrong_document").json()["run_id"]
    assert wait(first)["pending_kind"] == "vendor_action"
    second = client.post(f"/api/runs/{first}/resubmit-sample").json()["run_id"]
    run = wait(second)
    assert run["status"] == "approved" and run["attempt"] == 2
    assert [h["id"] for h in run["history"]] == [first, second]
    assert client.post(f"/api/runs/{first}/resubmit-sample").status_code == 409


def test_form_upload_with_corrected_fields():
    first = client.post("/api/runs/sample/04_edge_wrong_country_tax_id").json()["run_id"]
    wait(first)
    from app import samples
    pdf = (samples.SAMPLES / "04_edge_wrong_country_tax_id" / "ust_bestaetigung.pdf").read_bytes()
    response = client.post(f"/api/runs/{first}/resubmit",
                           data={"submission": json.dumps({"tax": {"tax_id": "DE293577185"}})},
                           files={"tax_certificate": ("ust.pdf", pdf, "application/pdf")})
    assert wait(response.json()["run_id"])["status"] == "approved"


def test_upload_rejects_non_pdf_and_bad_json():
    files = {"bank_letter": ("letter.png", b"\x89PNG....", "image/png")}
    assert client.post("/api/runs", data={"submission": "{}"}, files=files).status_code == 422
    assert client.post("/api/runs", data={"submission": "{nope"}).status_code == 422
    bad_country = json.dumps({"company": {"country": "XX"}})
    assert client.post("/api/runs", data={"submission": bad_country}).status_code == 422


def test_empty_form_runs_and_asks_for_everything():
    run = wait(client.post("/api/runs", data={"submission": "{}"}).json()["run_id"])
    assert run["status"] == "pending" and run["pending_kind"] == "vendor_action"
    assert run["outbox"] == []  # no email to write to; the notify stage says so
    notify = [e for e in run["events"] if e["stage"] == "notify" and e["state"] == "done"][0]
    assert "phone" in notify["summary"]
