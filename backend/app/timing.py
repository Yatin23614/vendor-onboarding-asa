"""When is a pending vendor really stuck? Ported from udyam-digital's stuck-order timing.

Learned from past onboardings: the 90th percentile of days vendors took to send what we asked for,
and of days reviewers took to settle a case. 9 in 10 cases move on within that time, so waiting
longer is unusual and worth a reminder. Without the card, fixed defaults are used.
"""

import datetime

from app.ml import cards

CARD = "follow_up_timing"
DEFAULTS = {"vendor_action": 7, "internal_review": 2}


def days(pending_kind: str) -> int:
    card = cards.live(CARD)
    value = card.params.get(pending_kind) if card else None
    return int(value) if isinstance(value, (int, float)) and value > 0 else DEFAULTS[pending_kind]


def follow_up(created_at: str, pending_kind: str | None, now: datetime.datetime | None = None) -> dict | None:
    """{'due': ISO date, 'days': n, 'overdue': bool} for a pending run, else None."""
    if pending_kind not in DEFAULTS:
        return None
    start = datetime.datetime.fromisoformat(created_at)
    n = days(pending_kind)
    due = start + datetime.timedelta(days=n)
    now = now or datetime.datetime.now(datetime.timezone.utc)
    return {"due": due.date().isoformat(), "days": n, "overdue": now > due}
