"""Reminders before an approved vendor's documents expire (30 days, 7 days, on the day), and the daily
clean-up of stale data. The happy India sample: insurance expires 2027-06-30, bank letter dated 2026-11-03
(so it turns a year old on 2027-11-03)."""

import datetime
import json
import threading

import pytest

from app import db, reminders
from tests.test_permissions import _settle
from tests.test_portal import BANNED, second_vendor, submit_and_wait

EXPIRY = datetime.date(2027, 6, 30)
LETTER_DUE = datetime.date(2027, 11, 3)


def days_before(day: datetime.date, n: int) -> datetime.date:
    return day - datetime.timedelta(days=n)


@pytest.fixture
def vendor(as_role):
    client = as_role("vendor")
    run_id = submit_and_wait(client, "01_happy_india")
    row = db.conn().execute("SELECT id FROM vendors WHERE run_id = ?", (run_id,)).fetchone()
    assert row is not None
    return client, row["id"], run_id


def insurance_mail():
    return [dict(r) for r in db.conn().execute(
        "SELECT * FROM outbox WHERE subject LIKE '%insurance%' ORDER BY id").fetchall()]


def kinds(items):
    return sorted((i["kind"], i["threshold"]) for i in items)


# ------------------------------------------------------------------ what is due

@pytest.mark.parametrize("left,threshold", [(31, None), (30, 30), (20, 30), (8, 30), (7, 7), (1, 7), (0, 0), (-4, 0)])
def test_thresholds_30_7_and_0(vendor, left, threshold):
    _, vendor_id, _ = vendor
    found = [i for i in reminders.due(days_before(EXPIRY, left)) if i["kind"] == "insurance"]
    if threshold is None:
        assert found == []
    else:
        assert [(i["vendor_id"], i["due_on"], i["threshold"]) for i in found] == [
            (vendor_id, EXPIRY.isoformat(), threshold)]


def test_the_bank_letter_goes_stale_365_days_after_its_date(vendor):
    _, vendor_id, _ = vendor
    assert [i for i in reminders.due(days_before(LETTER_DUE, 31)) if i["kind"] == "bank_letter"] == []
    found = [i for i in reminders.due(days_before(LETTER_DUE, 30)) if i["kind"] == "bank_letter"]
    assert [(i["vendor_id"], i["due_on"], i["threshold"]) for i in found] == [(vendor_id, "2027-11-03", 30)]


def test_a_newer_applied_bank_letter_replaces_the_onboarding_letter(vendor):
    _, vendor_id, _ = vendor
    checks = [{"id": "bank_letter_date", "result": "passed", "evidence": {"date": "2027-01-10"}}]
    db.conn().execute(
        "INSERT INTO bank_changes (id, vendor_id, owner_user_id, bank, document_key, checks, status, created_at, "
        "second_at) VALUES ('BC-1', ?, 1, '{}', 'k', ?, 'applied', '2027-01-12T00:00:00.000+00:00', "
        "'2027-01-13T00:00:00.000+00:00')", (vendor_id, json.dumps(checks)))
    found = [i for i in reminders.due(datetime.date(2028, 1, 1)) if i["kind"] == "bank_letter"]
    assert [i["due_on"] for i in found] == ["2028-01-10"]


def test_an_applied_change_without_a_stored_letter_date_uses_the_day_it_was_applied(vendor):
    _, vendor_id, _ = vendor
    db.conn().execute(
        "INSERT INTO bank_changes (id, vendor_id, owner_user_id, bank, document_key, checks, status, created_at, "
        "second_at) VALUES ('BC-2', ?, 1, '{}', 'k', '[]', 'applied', '2027-01-12T00:00:00.000+00:00', "
        "'2027-01-13T00:00:00.000+00:00')", (vendor_id,))
    found = [i for i in reminders.due(datetime.date(2028, 1, 1)) if i["kind"] == "bank_letter"]
    assert [i["due_on"] for i in found] == ["2028-01-13"]


def test_a_request_that_was_not_applied_does_not_move_the_letter_date(vendor):
    _, vendor_id, _ = vendor
    checks = [{"id": "bank_letter_date", "result": "passed", "evidence": {"date": "2027-05-01"}}]
    db.conn().execute(
        "INSERT INTO bank_changes (id, vendor_id, owner_user_id, bank, document_key, checks, status, created_at) "
        "VALUES ('BC-3', ?, 1, '{}', 'k', ?, 'rejected', '2027-05-02T00:00:00.000+00:00')",
        (vendor_id, json.dumps(checks)))
    found = [i for i in reminders.due(days_before(LETTER_DUE, 5)) if i["kind"] == "bank_letter"]
    assert [i["due_on"] for i in found] == ["2027-11-03"]


def test_a_vendor_that_is_not_approved_gets_none(as_role):
    client = as_role("vendor")
    submit_and_wait(client, "04_edge_wrong_country_tax_id")  # not approved, so no vendor record
    assert db.conn().execute("SELECT COUNT(*) FROM vendors WHERE run_id IS NOT NULL").fetchone()[0] == 0
    assert reminders.due(EXPIRY) == []
    assert reminders.run(EXPIRY) == 0


def test_a_closed_vendor_record_gets_none(vendor):
    _, vendor_id, _ = vendor
    db.conn().execute("UPDATE vendors SET status = 'closed' WHERE id = ?", (vendor_id,))
    assert reminders.due(EXPIRY) == []


# ------------------------------------------------------------------ queuing, once

def test_each_threshold_is_queued_once(vendor):
    _, _, run_id = vendor
    assert reminders.run(days_before(EXPIRY, 30)) == 1
    assert reminders.run(days_before(EXPIRY, 7)) == 1
    assert reminders.run(EXPIRY) == 1
    mail = insurance_mail()
    assert len(mail) == 3
    assert {m["run_id"] for m in mail} == {run_id}
    rows = db.conn().execute("SELECT kind, threshold FROM reminders ORDER BY threshold DESC").fetchall()
    assert [(r["kind"], r["threshold"]) for r in rows] == [("insurance", 30), ("insurance", 7), ("insurance", 0)]


def test_running_twice_in_one_day_queues_nothing_the_second_time(vendor):
    day = days_before(EXPIRY, 30)
    assert reminders.run(day) == 1
    assert reminders.run(day) == 0
    assert len(insurance_mail()) == 1


def test_a_later_day_inside_the_same_threshold_queues_nothing_new(vendor):
    assert reminders.run(days_before(EXPIRY, 30)) == 1
    assert reminders.run(days_before(EXPIRY, 20)) == 0
    assert len(insurance_mail()) == 1


def test_a_missed_day_sends_only_the_most_urgent_threshold(vendor):
    assert reminders.run(days_before(EXPIRY, 5)) == 1  # the job was down for weeks: one email, not two
    assert [r["threshold"] for r in db.conn().execute("SELECT threshold FROM reminders").fetchall()] == [7]


def test_two_runs_at_the_same_moment_queue_one_email(vendor):
    day = days_before(EXPIRY, 7)
    counts, errors = [], []
    barrier = threading.Barrier(2)

    def go():
        try:
            barrier.wait()
            counts.append(int(reminders.run(day)))
        except Exception as error:  # noqa: BLE001 - the test reports it
            errors.append(error)

    threads = [threading.Thread(target=go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert sorted(counts) == [0, 1]
    assert len(insurance_mail()) == 1
    assert db.conn().execute("SELECT COUNT(*) FROM reminders").fetchone()[0] == 1


def test_a_failed_email_leaves_no_reminder_row_so_the_next_run_tries_again(vendor, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("outbox down")

    monkeypatch.setattr(reminders, "_queue_email", boom)
    with pytest.raises(RuntimeError):
        reminders.run(days_before(EXPIRY, 30))
    assert db.conn().execute("SELECT COUNT(*) FROM reminders").fetchone()[0] == 0
    monkeypatch.undo()
    assert reminders.run(days_before(EXPIRY, 30)) == 1


def test_the_email_has_the_document_the_date_the_link_and_the_contact(vendor, monkeypatch):
    monkeypatch.setenv("VO_PUBLIC_URL", "https://vendors.example.test")
    monkeypatch.setenv("VO_PROCUREMENT_CONTACT", "buyers@example.test")
    reminders.run(days_before(EXPIRY, 30))
    [mail] = insurance_mail()
    assert mail["to_addr"] == "accounts@brightline-logistics.example"
    text = mail["subject"] + "\n" + mail["body"]
    assert "insurance certificate" in text
    assert "2027-06-30" in text
    assert "reply to this email or write to buyers@example.test" in mail["body"]
    assert "/portal" not in mail["body"]  # no renewal form for insurance: never send the vendor into /portal/new
    assert "Priya" in mail["body"]
    assert not BANNED.search(text), BANNED.search(text).group(0)
    assert "check" not in text.lower()


def test_the_bank_letter_email_says_what_to_send(vendor):
    reminders.run(days_before(LETTER_DUE, 7))
    [mail] = [dict(r) for r in db.conn().execute("SELECT * FROM outbox WHERE subject LIKE '%bank letter%'")]
    assert "2027-11-03" in mail["subject"] + mail["body"]
    assert "bank letter" in mail["body"]
    assert "/portal/bank-change" in mail["body"] and "/portal/new" not in mail["body"]
    assert not BANNED.search(mail["subject"] + mail["body"])


def test_a_renewed_document_starts_a_new_cycle_of_reminders(vendor):
    assert reminders.run(days_before(EXPIRY, 30)) == 1
    assert reminders.run(days_before(EXPIRY, 7)) == 1
    # The insurance is renewed: the new certificate expires a year later.
    year_on = datetime.date(2028, 6, 30)
    run_id = vendor[2]
    row = db.conn().execute("SELECT id, data FROM events WHERE run_id = ? AND stage = 'documents' AND state = 'done' "
                            "ORDER BY id DESC LIMIT 1", (run_id,)).fetchone()
    data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
    for e in data["extractions"]:
        if e["type"] == "insurance_certificate":
            e["fields"]["expiry_date"] = year_on.isoformat()
    db.conn().execute("UPDATE events SET data = ? WHERE id = ?", (db.dumps(data), row["id"]))
    reminders.run(days_before(year_on, 30))  # (the old bank letter is also past due by then: not what is tested)
    assert len([m for m in insurance_mail() if "2028-06-30" in m["subject"]]) == 1
    assert reminders.run(days_before(year_on, 30)) == 0
    assert len(insurance_mail()) == 3


def _key_columns(c) -> set:
    if isinstance(c, db.PgConnection):
        return {r["attname"] for r in c.execute(
            "SELECT att.attname FROM pg_constraint con JOIN pg_attribute att ON att.attrelid = con.conrelid "
            "AND att.attnum = ANY (con.conkey) WHERE con.conrelid = to_regclass('reminders') AND con.contype = 'p'"
        ).fetchall()}
    return {r[1] for r in c.execute("PRAGMA table_info(reminders)") if r[5]}


def test_an_old_reminders_table_gets_the_wider_key_and_keeps_its_rows():
    c = db.conn()
    c.execute("DROP TABLE reminders")
    c.execute("CREATE TABLE reminders (vendor_id TEXT NOT NULL, kind TEXT NOT NULL, threshold INTEGER NOT NULL, "
              "due_on TEXT NOT NULL, queued_at TEXT NOT NULL, PRIMARY KEY (vendor_id, kind, threshold))")
    c.execute("INSERT INTO reminders VALUES ('V-1', 'insurance', 30, '2027-06-30', 'then')")
    before = _key_columns(c)
    assert before == {"vendor_id", "kind", "threshold"}
    oid = c.execute("SELECT to_regclass('reminders')::oid AS oid").fetchone()["oid"] \
        if isinstance(c, db.PgConnection) else None
    db._widen_reminders_key(c, before)
    assert _key_columns(c) == {"vendor_id", "kind", "threshold", "due_on"}
    if oid is not None:  # Postgres: the same table (so its owner and grants), not a rebuilt one
        assert c.execute("SELECT to_regclass('reminders')::oid AS oid").fetchone()["oid"] == oid
    assert [(r["vendor_id"], r["queued_at"]) for r in c.execute("SELECT vendor_id, queued_at FROM reminders").fetchall()] == [("V-1", "then")]
    c.execute("INSERT INTO reminders VALUES ('V-1', 'insurance', 30, '2028-06-30', 'later')")
    assert c.execute("SELECT COUNT(*) FROM reminders").fetchone()[0] == 2
    db._widen_reminders_key(c, _key_columns(c))  # a second call is a no-op
    db._widen_reminders_key(c, {"vendor_id", "kind", "threshold"})  # even from a stale view, it looks again inside
    assert c.execute("SELECT COUNT(*) FROM reminders").fetchone()[0] == 2
    assert _key_columns(c) == {"vendor_id", "kind", "threshold", "due_on"}


def test_a_leftover_reminders_new_table_does_not_stop_the_sqlite_rebuild():
    c = db.conn()
    if isinstance(c, db.PgConnection):
        pytest.skip("SQLite rebuild path")
    c.execute("DROP TABLE reminders")
    c.execute("CREATE TABLE reminders (vendor_id TEXT NOT NULL, kind TEXT NOT NULL, threshold INTEGER NOT NULL, "
              "due_on TEXT NOT NULL, queued_at TEXT NOT NULL, PRIMARY KEY (vendor_id, kind, threshold))")
    c.execute("CREATE TABLE reminders_new (junk TEXT)")
    c.execute("INSERT INTO reminders VALUES ('V-1', 'insurance', 30, '2027-06-30', 'then')")
    db._widen_reminders_key(c, {"vendor_id", "kind", "threshold"})
    assert _key_columns(c) == {"vendor_id", "kind", "threshold", "due_on"}
    assert c.execute("SELECT COUNT(*) FROM reminders").fetchone()[0] == 1
    assert not c.in_transaction



def test_queuing_is_in_the_audit_trail(vendor):
    reminders.run(days_before(EXPIRY, 30))
    rows = db.conn().execute("SELECT action FROM audit WHERE action = 'reminder_queued'").fetchall()
    assert len(rows) == 1


def test_today_comes_from_vo_today(vendor, monkeypatch):
    monkeypatch.setenv("VO_TODAY", days_before(EXPIRY, 7).isoformat())
    assert [i["threshold"] for i in reminders.due() if i["kind"] == "insurance"] == [7]
    assert reminders.run() == 1


# ------------------------------------------------------------------ clean-up

def _stamp(days: int) -> str:
    gone = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    return gone.isoformat(timespec="milliseconds")


def test_old_verifier_answers_are_deleted_and_fresh_ones_kept():
    c = db.conn()
    for key, age in (("old", 91), ("edge", 89), ("new", 0)):
        c.execute("INSERT INTO verifications (service, key, outcome, checked_at) VALUES ('gleif', ?, 'confirmed', ?)",
                  (key, _stamp(age)))
    result = reminders.run(EXPIRY)
    assert result.purged_verifications == 1
    assert sorted(r["key"] for r in c.execute("SELECT key FROM verifications").fetchall()) == ["edge", "new"]


def test_drafts_untouched_for_30_days_are_deleted():
    c = db.conn()
    for user_id, age in ((101, 31), (102, 29)):
        c.execute("INSERT INTO drafts (user_id, data, updated_at) VALUES (?, '{}', ?)", (user_id, _stamp(age)))
    result = reminders.run(EXPIRY)
    assert result.purged_drafts == 1
    assert [r["user_id"] for r in c.execute("SELECT user_id FROM drafts").fetchall()] == [102]
    assert result.as_dict() == {"queued": 0, "purged_verifications": 0, "purged_drafts": 1}


def test_the_purge_never_touches_the_audit_trail():
    before = db.conn().execute("SELECT COUNT(*) FROM audit").fetchone()[0]
    db.conn().execute("INSERT INTO drafts (user_id, data, updated_at) VALUES (1, '{}', ?)", (_stamp(40),))
    reminders.run(EXPIRY)
    audit = [r["action"] for r in db.conn().execute("SELECT action FROM audit").fetchall()]
    assert len(audit) == before + 1 and audit[-1] == "retention_purge"


# ------------------------------------------------------------------ routes

def test_upcoming_lists_what_is_coming_up_for_staff(as_role, vendor, monkeypatch):
    _, vendor_id, _ = vendor
    monkeypatch.setenv("VO_TODAY", days_before(EXPIRY, 12).isoformat())
    body = as_role("viewer").get("/api/reminders/upcoming").json()
    [item] = [i for i in body if i["kind"] == "insurance"]
    assert item["vendor_id"] == vendor_id and item["legal_name"]
    assert item["due_on"] == "2027-06-30" and item["days_left"] == 12
    assert set(item) <= {"vendor_id", "legal_name", "kind", "due_on", "days_left", "threshold", "renew"}


def test_the_run_route_is_for_admins_and_needs_csrf(as_role, vendor, monkeypatch):
    monkeypatch.setenv("VO_TODAY", days_before(EXPIRY, 30).isoformat())
    for role in ("viewer", "reviewer"):
        assert as_role(role).post("/api/reminders/run").status_code == 403
    admin = as_role("admin")
    token = admin.headers.pop("X-CSRF-Token")
    assert admin.post("/api/reminders/run").status_code == 403
    admin.headers["X-CSRF-Token"] = token
    body = admin.post("/api/reminders/run").json()
    assert body == {"queued": 1, "purged_verifications": 0, "purged_drafts": 0}
    assert admin.post("/api/reminders/run").json()["queued"] == 0


def test_a_vendor_sees_only_their_own_notices(as_role, vendor, monkeypatch):
    client, _, _ = vendor
    other = second_vendor()
    submit_and_wait(other, "02_happy_germany_scanned")
    monkeypatch.setenv("VO_TODAY", days_before(EXPIRY, 12).isoformat())
    mine = client.get("/api/portal/notices").json()
    assert [(n["kind"], n["due_on"], n["days_left"]) for n in mine] == [("insurance", "2027-06-30", 12)]
    assert set(mine[0]) == {"kind", "due_on", "days_left", "renew"}
    assert [n for n in other.get("/api/portal/notices").json() if n["kind"] == "insurance"] == []


def test_a_vendor_with_no_approved_record_has_no_notices(as_role):
    assert as_role("vendor").get("/api/portal/notices").json() == []


def test_nothing_shows_before_the_first_threshold(vendor, monkeypatch):
    client, _, _ = vendor
    monkeypatch.setenv("VO_TODAY", days_before(EXPIRY, 31).isoformat())
    assert client.get("/api/portal/notices").json() == []


# ------------------------------------------------------------------ the script

def test_the_script_prints_the_counts_and_exits_0(vendor, monkeypatch, capsys):
    from scripts import send_reminders

    monkeypatch.setenv("VO_TODAY", days_before(EXPIRY, 30).isoformat())
    db.conn().execute("INSERT INTO drafts (user_id, data, updated_at) VALUES (7, '{}', ?)", (_stamp(40),))
    assert send_reminders.main() == 0
    out = capsys.readouterr().out
    assert "1 reminder queued" in out and "1 draft" in out and "0 verifier" in out


# ------------------------------------------------------------------ a vendor with no portal account (I1)

@pytest.fixture
def staff_vendor(monkeypatch):
    """A vendor added by staff (a sample run): no vendor account owns it, so it can't use /portal/bank-change."""
    from app import pipeline, samples
    from app.main import _submission

    monkeypatch.setenv("VO_VERIFIERS", "off")
    data, files = samples.load("01_happy_india")
    run_id = pipeline.create_run(_submission(data), files, source="sample:01_happy_india", background=False)
    row = db.conn().execute("SELECT id FROM vendors WHERE run_id = ?", (run_id,)).fetchone()
    assert row is not None
    assert db.conn().execute("SELECT owner_user_id FROM runs WHERE id = ?", (run_id,)).fetchone()[0] is None
    return row["id"], run_id


def test_a_bank_letter_email_without_a_vendor_account_says_to_email_it(staff_vendor, monkeypatch):
    monkeypatch.setenv("VO_PROCUREMENT_CONTACT", "buyers@example.test")
    reminders.run(days_before(LETTER_DUE, 7))
    [mail] = [dict(r) for r in db.conn().execute("SELECT * FROM outbox WHERE subject LIKE '%bank letter%'")]
    assert "/portal" not in mail["body"]
    assert "reply to this email or write to buyers@example.test" in mail["body"]
    assert "2027-11-03" in mail["subject"] + mail["body"]


def test_the_notice_says_to_email_without_a_vendor_account(staff_vendor):
    staff_id, _ = staff_vendor
    day = days_before(LETTER_DUE, 7)
    assert [i["renew"] for i in reminders.notices(staff_id, day) if i["kind"] == "bank_letter"] == ["email"]
    assert [i["renew"] for i in reminders.upcoming(day) if i["kind"] == "bank_letter"] == ["email"]


def test_the_notice_points_an_account_holder_to_the_bank_change_page(vendor):
    _, owned_id, _ = vendor
    day = days_before(LETTER_DUE, 7)
    assert [i["renew"] for i in reminders.notices(owned_id, day) if i["kind"] == "bank_letter"] == ["bank_change"]
    assert [i["renew"] for i in reminders.notices(owned_id, days_before(EXPIRY, 7))
            if i["kind"] == "insurance"] == ["email"]


# ------------------------------------------------------------------ an open bank change pauses the letter reminder (M1)

def test_an_open_bank_change_pauses_the_bank_letter_reminder(vendor):
    from tests.test_bank_changes import NEW_BANK, request_change

    client, vendor_id, _ = vendor
    day = days_before(LETTER_DUE, 7)
    assert "bank_letter" in {i["kind"] for i in reminders.due(day)}
    response = request_change(client, NEW_BANK)
    assert response.status_code == 201, response.text
    change_id = response.json()["id"]
    for status in ("awaiting_first", "awaiting_second", "needs_vendor"):
        db.conn().execute("UPDATE bank_changes SET status = ? WHERE id = ?", (status, change_id))
        assert {i["kind"] for i in reminders.due(day)} == {"insurance"}, status
        assert reminders.run(day) in (0, 1)
        assert not db.conn().execute("SELECT 1 FROM outbox WHERE subject LIKE '%bank letter%'").fetchone()
    db.conn().execute("UPDATE bank_changes SET status = 'rejected' WHERE id = ?", (change_id,))
    assert "bank_letter" in {i["kind"] for i in reminders.due(day)}  # a closed request no longer holds it back
