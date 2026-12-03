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
    assert names[0] == "01_happy_india" and len(names) == 15 and names == sorted(names)
    assert names[-1] == "15_edge_signed_certificate_changed"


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


def test_reviewer_can_settle_internal_review(monkeypatch):
    monkeypatch.setenv("OCR_ENGINE", "off")  # the scan then can't be read, so it waits for a person
    run_id = client.post("/api/runs/sample/02_happy_india_scanned").json()["run_id"]
    assert wait(run_id)["pending_kind"] == "internal_review"
    response = client.post(f"/api/runs/{run_id}/review",
                           json={"action": "approve", "note": "Read scan by hand; matches."})
    run = response.json()
    assert run["status"] == "approved" and run["result"]["decision"]["vendor_id"].startswith("V-")
    assert client.post(f"/api/runs/{run_id}/review",
                       json={"action": "approve", "note": "again"}).status_code == 409


def test_resubmission_links_attempts():
    first = client.post("/api/runs/sample/07_edge_wrong_document").json()["run_id"]
    assert wait(first)["pending_kind"] == "vendor_action"
    second = client.post(f"/api/runs/{first}/resubmit-sample").json()["run_id"]
    run = wait(second)
    assert run["status"] == "approved" and run["attempt"] == 2
    assert [h["id"] for h in run["history"]] == [first, second]
    assert client.post(f"/api/runs/{first}/resubmit-sample").status_code == 409


def test_form_upload_with_corrected_fields():
    first = client.post("/api/runs/sample/04_edge_wrong_type_tax_id").json()["run_id"]
    wait(first)
    from app import samples
    pdf = (samples.SAMPLES / "04_edge_wrong_type_tax_id" / "gst_certificate.pdf").read_bytes()
    response = client.post(f"/api/runs/{first}/resubmit",
                           data={"submission": json.dumps({"tax": {"tax_id": "07AAECY4410M1Z5"}})},
                           files={"tax_certificate": ("gst.pdf", pdf, "application/pdf")})
    assert wait(response.json()["run_id"])["status"] == "approved"


def test_models_page_lists_every_card_with_shadow_and_drift():
    wait(client.post("/api/runs/sample/01_happy_india").json()["run_id"])
    models = {m["name"]: m for m in client.get("/api/models").json()}
    assert {"scan_quality", "scan_forgery", "names", "vendor_risk", "follow_up_timing"} <= set(models)
    assert all("params" not in m for m in models.values())  # weights stay on the server
    risk = models["vendor_risk"]
    assert risk["drift"]["label"] == "not enough data" and risk["drift"]["rows"] == 1
    assert risk["shadow"]["runs"] == 1


def test_run_list_has_risk_and_follow_up():
    wait(client.post("/api/runs/sample/03_edge_personal_bank_account").json()["run_id"])
    row = client.get("/api/runs").json()[0]
    assert row["risk_band"] in ("low", "medium", "high") and 0 < row["risk_chance"] < 1
    assert row["follow_up"]["days"] >= 1 and row["follow_up"]["overdue"] is False


def test_ela_picture_name_is_validated():
    assert client.get("/api/ela/..%2F..%2Fetc%2Fpasswd").status_code == 404
    assert client.get("/api/ela/" + "0" * 24 + ".png").status_code == 404


def test_upload_rejects_non_pdf_and_bad_json():
    files = {"bank_letter": ("letter.png", b"\x89PNG....", "image/png")}
    response = client.post("/api/runs", data={"submission": "{}"}, files=files)
    assert response.status_code == 422
    assert response.json() == {"detail": "The bank letter or cancelled cheque is not a PDF."}


def test_a_non_pdf_error_never_echoes_the_uploaded_filename():
    """The filename is whatever the sender typed: it must not come back in a response (or a log line built from it)."""
    planted = "<img src=x onerror=alert(1)>-SECRET-NAME.png"
    files = {"tax_certificate": (planted, b"GIF89a....", "image/gif")}
    response = client.post("/api/runs", data={"submission": "{}"}, files=files)
    assert response.status_code == 422
    assert "SECRET-NAME" not in response.text and "onerror" not in response.text
    assert response.json() == {"detail": "The tax registration certificate is not a PDF."}
    response = client.post("/api/runs", data={"submission": "{nope"})
    assert response.status_code == 422 and response.json() == {"detail": "submission must be JSON"}
    bad_country = json.dumps({"company": {"country": "XX"}})
    response = client.post("/api/runs", data={"submission": bad_country})
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert [tuple(e["loc"]) for e in detail] == [("company", "country")]
    assert all(set(e) == {"loc", "msg", "type"} for e in detail) and "input" not in response.text


def test_staff_422_does_not_echo_bank_fields():
    bad = {"bank": {"account_number": {"secret": "123456789012"}}, "annual_spend_usd": "SECRET-TEXT"}
    response = client.post("/api/runs", data={"submission": json.dumps(bad)})
    assert response.status_code == 422
    assert "123456789012" not in response.text and "SECRET-TEXT" not in response.text
    assert all(set(e) <= {"loc", "msg", "type"} for e in response.json()["detail"])


def test_empty_form_runs_and_asks_for_everything():
    run = wait(client.post("/api/runs", data={"submission": "{}"}).json()["run_id"])
    assert run["status"] == "pending" and run["pending_kind"] == "vendor_action"
    assert run["outbox"] == []  # no email to write to; the notify stage says so
    notify = [e for e in run["events"] if e["stage"] == "notify" and e["state"] == "done"][0]
    assert "phone" in notify["summary"]
