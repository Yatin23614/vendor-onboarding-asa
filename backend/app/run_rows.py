"""The run rows shown in lists: one place, so the runs list and the dashboard queue have the same fields."""

from app import db, timing

_COLUMNS = ("SELECT id, created_at, finished_at, status, pending_kind, vendor_name, country, source, parent_id, "
            "superseded_by, attempt, risk_chance, risk_band, json_extract(result, '$.decision.headline') AS headline, "
            "json_extract(result, '$.decision.vendor_id') AS vendor_id, "
            "json_extract(result, '$.duration_ms') AS duration_ms FROM runs")


def run_rows(where: str = "", params: tuple | list = (), order: str = "created_at DESC", limit: int = 200) -> list[dict]:
    sql = f"{_COLUMNS}{' WHERE ' + where if where else ''} ORDER BY {order} LIMIT ?"
    rows = [dict(r) for r in db.conn().execute(sql, [*params, limit]).fetchall()]
    for r in rows:
        r["follow_up"] = timing.follow_up(r["created_at"], r["pending_kind"]) if r["status"] == "pending" else None
    return rows
