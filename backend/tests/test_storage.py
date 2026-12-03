"""ADR-0003: storage per use case. Runs on SQLite by default and on Postgres with VO_DB_URL set."""

import json
import shutil

import pytest

from app import analytics, db, files, pipeline, registry, samples
from app.main import _submission, app
from fastapi.testclient import TestClient


def run(name: str) -> str:
    data, docs = samples.load(name)
    return pipeline.create_run(_submission(data), docs, source=f"sample:{name}", background=False)


def status(run_id):
    return db.conn().execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()[0]


# ---------------------------------------------------------------- audit trail

def test_audit_trail_is_a_verified_chain():
    run("01_happy_india")
    check = db.verify_audit()
    assert check["ok"] and check["rows"] >= 4  # received, vendor created, notified, decision


def test_audit_trail_refuses_edits_and_deletes():
    run("01_happy_india")
    for sql in ("UPDATE audit SET actor = 'someone else'", "DELETE FROM audit"):
        with pytest.raises(Exception, match="append-only"):
            db.conn().execute(sql)


def test_an_edited_audit_line_breaks_the_chain():
    """Someone with raw database access drops the guard and rewrites history: verify_audit notices."""
    run("01_happy_india")
    c = db.conn()
    if db.dialect() == "postgres":
        c.execute("DROP TRIGGER audit_append_only ON audit")
    else:
        c.execute("DROP TRIGGER audit_no_update")
    c.execute("UPDATE audit SET actor = 'demo2' WHERE action = 'submission_received'")
    check = db.verify_audit()
    assert not check["ok"] and check["broken_at"] is not None


# ---------------------------------------------------------------- one transaction per decision

def test_a_failed_decision_write_leaves_nothing_half_done(monkeypatch):
    real = db.audit

    def failing(run_id, action, *args, **kwargs):
        if action == "decision":
            raise RuntimeError("disk full")
        return real(run_id, action, *args, **kwargs)
    monkeypatch.setattr(db, "audit", failing)
    run_id = run("01_happy_india")
    assert status(run_id) == "error"
    c = db.conn()
    assert c.execute("SELECT COUNT(*) FROM vendors WHERE run_id = ?", (run_id,)).fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM outbox WHERE run_id = ?", (run_id,)).fetchone()[0] == 0
    actions = [r[0] for r in c.execute("SELECT action FROM audit WHERE run_id = ?", (run_id,)).fetchall()]
    assert "vendor_created" not in actions and "vendor_notified" not in actions


# ---------------------------------------------------------------- files

def test_documents_are_stored_once_by_content():
    first, second = run("01_happy_india"), run("01_happy_india")
    keys = [r[0] for r in db.conn().execute("SELECT path FROM documents WHERE run_id IN (?, ?)", (first, second))]
    assert len(keys) == 8 and len(set(keys)) == 4 and all(k.startswith("uploads/") for k in keys)
    client = TestClient(app)
    doc_id = db.conn().execute("SELECT id FROM documents WHERE run_id = ?", (first,)).fetchone()[0]
    response = client.get(f"/api/documents/{doc_id}")
    assert response.status_code == 200 and response.content[:5] == b"%PDF-"


def test_file_keys_cannot_escape_the_store():
    with pytest.raises(ValueError):
        files.store().put("../outside.txt", b"x")


def test_concurrent_writers_of_one_file_use_independent_temporary_files(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path
    from threading import Barrier

    ready = Barrier(2)
    replace = Path.replace

    def together(path, target):
        ready.wait(timeout=10)  # both complete their temporary write before either can publish it
        return replace(path, target)

    monkeypatch.setattr(Path, 'replace', together)
    store = files.LocalFiles(tmp_path)
    data = b'synthetic file bytes' * 100
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: store.put('uploads/shared.pdf', data), range(2)))
    assert store.get('uploads/shared.pdf') == data
    assert list((tmp_path / 'uploads').glob('*.part')) == []


def test_a_store_that_returns_different_bytes_is_caught():
    key = files.put(b"%PDF-1.4 genuine", "uploads", "pdf")
    files.store().local_path(key).write_bytes(b"scrambled")  # what a misbehaving store hands back
    with pytest.raises(files.CorruptFile):
        files.get(key)


def test_s3_file_store(monkeypatch, tmp_path):
    moto = pytest.importorskip("moto")
    import boto3

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        boto3.client("s3").create_bucket(Bucket="vo-files")
        monkeypatch.setenv("VO_FILES_URL", "s3://vo-files/onboarding")
        key = files.put(b"%PDF-1.4 test", "uploads", "pdf")
        assert files.get(key) == b"%PDF-1.4 test"
        assert files.local_path(key).read_bytes() == b"%PDF-1.4 test"  # cached copy for the PDF readers
        assert files.get("uploads/missing.pdf") is None
        run_id = run("01_happy_india")  # the whole process, with every byte in the bucket
        assert status(run_id) == "approved"


# ---------------------------------------------------------------- registry snapshots

def test_each_run_records_the_lists_it_was_checked_against():
    run_id = run("01_happy_india")
    result = json.loads(db.conn().execute("SELECT result FROM runs WHERE id = ?", (run_id,)).fetchone()[0])
    assert set(result["registry"]) == {"tax_registry", "sanctions"}
    stored = {r[0] for r in db.conn().execute("SELECT id FROM registry_snapshots")}
    assert set(result["registry"].values()) <= stored


def test_recheck_reproduces_an_old_decision_and_shows_what_changed_since(monkeypatch, tmp_path):
    run_id = run("01_happy_india")
    data = tmp_path / "data"
    shutil.copytree(registry.DATA, data)
    with open(data / "sanctions.csv", "a", encoding="utf-8") as f:
        f.write("Brightline Logistics Private Limited,Demo Consolidated Sanctions,IN,2026-11-28\n")
    monkeypatch.setattr(registry, "DATA", data)

    answer = pipeline.recheck(run_id)
    assert answer["reproduced"] is True                       # the old lists give the old answer
    assert answer["as_of_run"]["sanctions:vendor"] == "passed"
    assert answer["today"]["sanctions:vendor"] == "failed"    # today's list has the vendor on it
    assert answer["changed_since"] == ["sanctions:account_holder", "sanctions:vendor"]  # same company name
    assert answer["snapshots"]["sanctions"] != answer["today_snapshots"]["sanctions"]


# ---------------------------------------------------------------- search and analytics

def test_similar_vendor_names_are_found():
    found = registry.vendors_similar(db.conn(), "Summit Stationary Pvt Ltd")
    # Two vendors share the name since ADR-0011 (V-1017 in India, V-1031 in the US); both are found, on both stores
    assert {f["id"] for f in found} >= {"V-1017", "V-1031"}
    assert found[0]["legal_name"].upper().startswith("SUMMIT STATIONERY")


@pytest.mark.skipif(not analytics.available(), reason="duckdb not installed")
def test_parquet_export_and_duckdb_history():
    for name in ("01_happy_india", "05_edge_borrowed_gstin", "03_edge_personal_bank_account"):
        run(name)
    counts = analytics.export()
    assert counts["runs"] == 3 and counts["checks"] > 50 and counts["documents"] == 11
    summary = analytics.summary()
    assert sum(d["runs"] for d in summary["by_day"]) == 3
    assert summary["approved_first_time"] == pytest.approx(1 / 3)
    assert summary["read_locally"] > 0.5
    kinds = {p["kind"] for p in summary["top_problems"]}
    assert "tax_registry" in kinds  # Sahyadri's borrowed GSTIN


def test_sqlite_style_sql_is_translated_for_postgres():
    sql = db.to_postgres("SELECT AVG(json_extract(result, '$.duration_ms')), json_extract(result, '$.decision.headline') "
                         "FROM runs WHERE id LIKE 'V-%' AND x = ?")
    assert "AVG((result #>> '{duration_ms}')::numeric)" in sql
    assert "(result #>> '{decision,headline}')" in sql
    assert "LIKE 'V-%%'" in sql and sql.endswith("= %s")


def test_a_users_table_from_before_must_change_password_gets_the_column():
    from app import auth

    db.conn().execute("ALTER TABLE users DROP COLUMN must_change_password")  # as an earlier version made it
    db.conn().execute("INSERT INTO users (email, name, role, password_hash, active, created_at, password_changed_at) "
                      "VALUES ('old@example.test', 'Old', 'admin', 'x', 1, '2026-11-01', '2026-11-01')")
    db._initialised.clear()
    db._local.conns = {}
    from scripts import migrate

    migrate.main()  # the same path the app takes on start-up
    assert auth.find_user("old@example.test")["must_change_password"] == 0


def test_schema_comments_have_no_semicolons():
    """The Postgres schema is run statement by statement, split on ';', so a ';' inside a -- comment breaks it
    (it did once, in the login_events.ok comment)."""
    from app import db

    for line in db.TABLES.splitlines():
        if "--" in line:
            assert ";" not in line.split("--", 1)[1], line
