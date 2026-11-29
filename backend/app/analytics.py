"""History and analytics on a copy of the data (ADR-0003), so long scans never slow live runs.

`export()` copies finished runs out of the system of record (SQLite or Postgres) into Parquet files:
one row per run, one per check, one per document read. `summary()` answers the history questions
with DuckDB over those files. DuckDB is a library, not a server; it is optional (requirements-prod.txt).

    cd backend && ../.venv/bin/python -m scripts.export_parquet
"""

import datetime
import json
from pathlib import Path

from app import db

RUN_COLUMNS = ["id VARCHAR", "created_at TIMESTAMP", "day DATE", "status VARCHAR", "pending_kind VARCHAR",
               "country VARCHAR", "source VARCHAR", "attempt INTEGER", "latest BOOLEAN", "risk_chance DOUBLE",
               "risk_band VARCHAR", "duration_ms INTEGER"]
CHECK_COLUMNS = ["run_id VARCHAR", "check_id VARCHAR", "kind VARCHAR", "stage VARCHAR", "title VARCHAR",
                 "result VARCHAR", "severity VARCHAR"]
DOC_COLUMNS = ["run_id VARCHAR", "doc_type VARCHAR", "reader VARCHAR", "method VARCHAR"]


def warehouse() -> Path:
    return db.VAR / "warehouse"


def available() -> bool:
    try:
        import duckdb  # noqa: F401
    except ImportError:
        return False
    return True


def _rows():
    c = db.conn()
    runs, checks, docs = [], [], []
    for r in c.execute("SELECT * FROM runs WHERE result IS NOT NULL ORDER BY created_at").fetchall():
        result = json.loads(r["result"])
        created = datetime.datetime.fromisoformat(r["created_at"])
        runs.append((r["id"], created.replace(tzinfo=None), created.date(), r["status"], r["pending_kind"], r["country"],
                     r["source"], r["attempt"], r["superseded_by"] is None, r["risk_chance"], r["risk_band"],
                     result.get("duration_ms")))
        for item in result.get("checks", []):
            checks.append((r["id"], item["id"], item["id"].split(":")[0], item.get("stage"), item.get("title"),
                           item["result"], item.get("severity")))
    for e in c.execute("SELECT run_id, data FROM events WHERE stage = 'documents' AND state = 'done'").fetchall():
        for d in (json.loads(e["data"]) if e["data"] else {}).get("extractions", []):
            docs.append((e["run_id"], d.get("type"), d.get("reader"), d.get("method")))
    return runs, checks, docs


def export() -> dict:
    """Write runs.parquet, checks.parquet and documents.parquet; returns row counts."""
    import duckdb

    out = warehouse()
    out.mkdir(parents=True, exist_ok=True)
    runs, checks, docs = _rows()
    con = duckdb.connect()
    counts = {}
    for name, columns, rows in (("runs", RUN_COLUMNS, runs), ("checks", CHECK_COLUMNS, checks),
                                ("documents", DOC_COLUMNS, docs)):
        con.execute(f"CREATE TABLE {name} ({', '.join(columns)})")
        if rows:
            con.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(columns))})", rows)
        target = out / f"{name}.parquet"
        con.execute(f"COPY {name} TO '{target.as_posix()}' (FORMAT parquet)")
        counts[name] = len(rows)
    (out / "exported_at.txt").write_text(db.now())
    con.close()
    return counts


def summary() -> dict | None:
    """History from the last export, or None if there is none yet."""
    if not available() or not (warehouse() / "runs.parquet").exists():
        return None
    import duckdb

    w = warehouse().as_posix()
    con = duckdb.connect()
    con.execute(f"CREATE VIEW runs AS SELECT * FROM read_parquet('{w}/runs.parquet')")
    con.execute(f"CREATE VIEW checks AS SELECT * FROM read_parquet('{w}/checks.parquet')")
    con.execute(f"CREATE VIEW documents AS SELECT * FROM read_parquet('{w}/documents.parquet')")

    def rows(sql):
        cursor = con.execute(sql)
        names = [d[0] for d in cursor.description]
        return [dict(zip(names, r)) for r in cursor.fetchall()]

    by_day = rows("SELECT day::VARCHAR AS day, count(*) AS runs, "
                  "count(*) FILTER (WHERE status = 'approved') AS approved, "
                  "count(*) FILTER (WHERE status = 'rejected') AS rejected, "
                  "count(*) FILTER (WHERE status = 'pending') AS pending "
                  "FROM runs GROUP BY day ORDER BY day")
    problems = rows("SELECT kind, any_value(title) AS example, count(*) AS times FROM checks "
                    "WHERE result IN ('failed', 'review') GROUP BY kind ORDER BY times DESC, kind LIMIT 8")
    first_try = rows("SELECT avg(CASE WHEN status = 'approved' THEN 1 ELSE 0 END) AS share FROM runs WHERE attempt = 1")
    readers = rows("SELECT avg(CASE WHEN reader = 'local' THEN 1 ELSE 0 END) AS local_share, count(*) AS documents "
                   "FROM documents")
    speed = rows("SELECT median(duration_ms) AS median_ms FROM runs")
    con.close()
    return {
        "exported_at": (warehouse() / "exported_at.txt").read_text().strip(),
        "by_day": by_day,
        "top_problems": problems,
        "approved_first_time": first_try[0]["share"],
        "read_locally": readers[0]["local_share"],
        "documents": readers[0]["documents"],
        "median_duration_ms": speed[0]["median_ms"],
    }
