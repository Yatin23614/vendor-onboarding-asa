"""Shadow runs (from udyam-digital): a challenger model scores the same thing as the live one and we
count how often they agree. A shadow score is never shown to the vendor or used in a decision."""

from app import db

NUMBER_TOLERANCE = 0.05


def record(model: str, key: str, live: float | str, shadow: float | str) -> None:
    """`key` is a run id, never personal data."""
    db.conn().execute("INSERT INTO shadow_runs (model, key, live, shadow, at) VALUES (?, ?, ?, ?, ?)",
                      (model, key, str(live), str(shadow), db.now()))


def _agree(live: str, shadow: str) -> bool:
    try:
        return abs(float(live) - float(shadow)) <= NUMBER_TOLERANCE
    except ValueError:
        return live == shadow


def summary(model: str) -> dict:
    rows = db.conn().execute("SELECT live, shadow FROM shadow_runs WHERE model = ?", (model,)).fetchall()
    if not rows:
        return {"runs": 0, "agreement": None}
    agree = sum(_agree(r["live"], r["shadow"]) for r in rows)
    return {"runs": len(rows), "agreement": round(agree / len(rows), 3)}
