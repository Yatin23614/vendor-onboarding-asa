"""Queue the reminder emails that are due, and delete stale data. Run it once a day (cron, or the scheduler).

    cd backend && ../.venv/bin/python -m scripts.send_reminders

Safe to run again the same day: a reminder already queued is never queued twice. VO_TODAY sets "today".
"""

from app import reminders


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def main() -> int:
    result = reminders.run()
    print(f"{_plural(result.queued, 'reminder')} queued. Purged {_plural(result.purged_verifications, 'verifier answer')}"
          f" and {_plural(result.purged_drafts, 'draft')}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
