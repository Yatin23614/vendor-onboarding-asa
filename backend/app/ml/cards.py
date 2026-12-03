"""Model cards: one JSON file per model in backend/models/, written by scripts/train_models.py.

A card says what the model is for, what it is allowed to do, what it learned from, how it scored on
data it never saw, and whether it is live, in shadow (scored and logged, never shown or used) or off.
"""

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

MODELS = Path(os.environ.get("VO_MODELS_DIR", Path(__file__).resolve().parents[2] / "models"))
_cache: dict[str, tuple[float, "Card"]] = {}


@dataclass
class Card:
    name: str
    title: str
    kind: str
    status: str  # live | shadow | off
    purpose: str
    allowed_to: str
    trained_on: str
    metrics: dict = field(default_factory=dict)
    params: dict = field(default_factory=dict)
    trained_at: str = ""


def path(name: str) -> Path:
    return MODELS / f"{name}.json"


def load_card(name: str) -> Card | None:
    p = path(name)
    if not p.exists():
        return None
    mtime = p.stat().st_mtime
    hit = _cache.get(name)
    if hit and hit[0] == mtime:
        return hit[1]
    card = Card(**json.loads(p.read_text(encoding="utf-8")))
    _cache[name] = (mtime, card)
    return card


def live(name: str) -> Card | None:
    card = load_card(name)
    return card if card and card.status == "live" else None


def save_card(card: Card) -> None:
    MODELS.mkdir(parents=True, exist_ok=True)
    path(card.name).write_text(json.dumps(asdict(card), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    _cache.pop(card.name, None)


def all_cards() -> list[Card]:
    return [load_card(p.stem) for p in sorted(MODELS.glob("*.json"))]
