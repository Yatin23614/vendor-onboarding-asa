"""Copy finished runs into the Parquet warehouse (backend/var/warehouse) for DuckDB analytics.

    cd backend && ../.venv/bin/python -m scripts.export_parquet

Run it nightly in production (cron); the dashboard's live numbers don't depend on it.
"""

import json

from app import analytics


def main():
    counts = analytics.export()
    print("Exported", ", ".join(f"{n} {name}" for name, n in counts.items()))
    print(json.dumps(analytics.summary(), indent=1, default=str))


if __name__ == "__main__":
    main()
