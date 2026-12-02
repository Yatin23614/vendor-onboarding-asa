"""What the read-only viewer role sees of bank details (security M2, H1 review I1), and document downloads
with any filename (security M3)."""

import json

from app import bank_changes, db
from app.main import content_disposition
from tests.test_bank_changes import APPROVE, created
from tests.test_portal import submit_and_wait
from tests.test_scenarios import needs_ocr

ACCOUNT = "50200041873365"  # the happy India sample's account number


def _india_run(as_role) -> str:
    return submit_and_wait(as_role("vendor"), "01_happy_india")


def test_a_viewer_sees_the_run_with_the_account_masked_to_its_last_4(as_role):
    run_id = _india_run(as_role)
    text = as_role("viewer").get(f"/api/runs/{run_id}").text
    assert ACCOUNT not in text
    run = json.loads(text)
    assert run["submission"]["bank"]["account_number"] == "•••• 3365"
    assert run["submission"]["bank"]["ifsc"] == "SFHB0000123"  # not an account number
    # Phones and postcodes stay readable: they are not bank accounts.
    assert run["submission"]["contact"]["phone"] == "+91 98200 11223"
    assert run["submission"]["company"]["address"]["postal_code"] == "421302"


def test_a_reviewer_still_sees_the_full_account(as_role):
    run_id = _india_run(as_role)
    for role in ("reviewer", "admin"):
        run = as_role(role).get(f"/api/runs/{run_id}").json()
        assert run["submission"]["bank"]["account_number"] == ACCOUNT


def test_the_live_stream_is_masked_for_a_viewer(as_role):
    run_id = _india_run(as_role)
    assert ACCOUNT not in as_role("viewer").get(f"/api/runs/{run_id}/events").text
    assert ACCOUNT in as_role("reviewer").get(f"/api/runs/{run_id}/events").text


def _documents(run_id: str) -> dict:
    return {r["declared_type"]: r["id"] for r in
            db.conn().execute("SELECT id, declared_type FROM documents WHERE run_id = ?", (run_id,)).fetchall()}


def test_the_bank_letter_is_for_reviewers_and_up(as_role):
    docs = _documents(_india_run(as_role))
    viewer = as_role("viewer")
    refused = viewer.get(f"/api/documents/{docs['bank_letter']}")
    assert refused.status_code == 403 and refused.json()["detail"] == "Your role can't do this"
    assert viewer.get(f"/api/documents/{docs['tax_certificate']}").status_code == 200  # other documents stay open
    for role in ("reviewer", "admin"):
        assert as_role(role).get(f"/api/documents/{docs['bank_letter']}").status_code == 200


def test_the_runs_list_is_clamped(as_role):
    _india_run(as_role)
    viewer = as_role("viewer")
    assert len(viewer.get("/api/runs?limit=-1").json()) == 1  # was every run (SQLite LIMIT -1)
    assert len(viewer.get("/api/runs?limit=0").json()) == 1
    assert viewer.get("/api/runs?limit=100000").status_code == 200


# ------------------------------------------------------------------ filenames (M3)

def test_a_hindi_filename_downloads_instead_of_a_500(as_role):
    run_id = _india_run(as_role)
    doc_id = _documents(run_id)["tax_certificate"]
    db.conn().execute("UPDATE documents SET filename = ? WHERE id = ?", ("जीएसटी प्रमाणपत्र.pdf", doc_id))
    response = as_role("reviewer").get(f"/api/documents/{doc_id}")
    assert response.status_code == 200
    header = response.headers["content-disposition"]
    assert header.startswith('inline; filename="')
    assert "filename*=UTF-8''%E0%A4%9C" in header
    header.encode("latin-1")  # what the server must be able to send


def test_content_disposition_has_an_ascii_fallback_and_no_injection():
    assert content_disposition("letter.pdf") == "inline; filename=\"letter.pdf\"; filename*=UTF-8''letter.pdf"
    hindi = content_disposition("बैंक पत्र.pdf")
    assert hindi.startswith('inline; filename="____ ____.pdf"; filename*=UTF-8\'\'%E0%A4%AC')
    nasty = content_disposition('a"b\r\nSet-Cookie: x=1.pdf')
    assert "\r" not in nasty and "\n" not in nasty
    assert nasty.split(";")[1].count('"') == 2
    assert content_disposition(None) == "inline; filename=\"document.pdf\"; filename*=UTF-8''document.pdf"
    content_disposition("银行.pdf").encode("latin-1")


# ------------------------------------------------------------------ bank-change history (H1 review M2)

def test_the_history_shows_the_called_number_but_masks_account_numbers(as_role):
    _, _, change_id = created(as_role)
    reviewer = as_role("reviewer")
    assert reviewer.post(f"/api/bank-changes/{change_id}/approve", json=APPROVE).status_code == 200
    detail = reviewer.get(f"/api/bank-changes/{change_id}").json()
    [line] = [h for h in detail["history"] if h["action"] == "bank_change_approved"]
    assert line["detail"]["called_number"] == "+91 98200 11223"
    assert line["detail"]["phone_on_file"] == "+91 98200 11223"
    text = json.dumps(detail)
    assert "50200099887766" not in text and ACCOUNT not in text


def test_mask_text_leaves_phones_but_not_exact_account_spellings():
    masked = bank_changes.mask_text({"phone": "+91 98200 11223", "note": "paid into 50200099887766",
                                     "called_number": "50200099887766"}, ["50200099887766"])
    assert masked["phone"] == "+91 98200 11223"
    assert masked["note"] == "paid into •••• 7766"
    assert masked["called_number"] == "•••• 7766"


@needs_ocr
def test_a_viewer_cannot_open_the_editing_map_of_a_bank_letter(as_role):
    """Final review I3: the editing map is the scan itself, cropped to the edited area (on sample 08 the account
    number). It is for reviewers, like the letter."""
    from tests.test_permissions import _settle

    run_id = as_role("reviewer").post("/api/runs/sample/08_edge_edited_scan").json()["run_id"]
    _settle()
    result = json.loads(db.conn().execute("SELECT result FROM runs WHERE id = ?", (run_id,)).fetchone()[0])
    maps = [c["evidence"]["ela_map"] for c in result["checks"] if (c.get("evidence") or {}).get("ela_map")]
    assert maps, "sample 08 must give an editing map, or this test checks nothing"
    assert as_role("viewer").get(f"/api/ela/{maps[0]}").status_code == 403
    for role in ("reviewer", "admin"):
        response = as_role(role).get(f"/api/ela/{maps[0]}")
        assert response.status_code == 200 and response.headers["content-type"] == "image/png"


def test_the_run_page_hides_the_editing_map_from_viewers():
    from pathlib import Path

    source = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "pages" / "run" / "StageDetail.jsx").read_text()
    assert "const seesMap = can(user, 'reviewer')" in source
    assert "{scan.ela_map && seesMap && (" in source


def test_the_live_stream_masks_a_short_account_number_seen_only_in_an_event(as_role):
    """Final review M2: the stream masks with the same exact values as get_run, also values that first appear
    in a new event (a letter's 5-digit account number is too short for the shape-based masking)."""
    run_id = _india_run(as_role)
    c = db.conn()
    last = c.execute("SELECT MAX(id) FROM events WHERE run_id = ?", (run_id,)).fetchone()[0]
    for stage, data in (("documents", {"letter": {"account_number": "48217"}, "reason": "The letter says 48217."}),
                        ("complete", None)):
        c.execute("INSERT INTO events (run_id, at, stage, state, summary, data) VALUES (?, ?, ?, 'done', ?, ?)",
                  (run_id, db.now(), stage, "account 48217" if data else "done", db.dumps(data) if data else None))
    viewer = as_role("viewer").get(f"/api/runs/{run_id}/events?after={last}").text
    assert "48217" not in viewer and "8217" in viewer
    assert "48217" in as_role("reviewer").get(f"/api/runs/{run_id}/events?after={last}").text
