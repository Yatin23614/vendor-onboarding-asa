"""Write frontend/src/countries.json from app/countries.py (ADR-0011). Run from backend/ after changing the table:
    python -m scripts.export_countries
tests/test_countries.py fails while the two differ."""

import json
from pathlib import Path

from app import countries

OUT = Path(__file__).resolve().parents[2] / "frontend" / "src" / "countries.json"


def main() -> None:
    OUT.write_text(json.dumps(countries.export(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
