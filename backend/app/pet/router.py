"""Pip's question router: a small network that guesses which help page a question is about.

It only picks a page to look in (or "other", which Pip refuses). It cannot answer, approve or decide."""

import re
import zlib

from app.ml import cards
from app.ml.mlp import mlp_predict

CARD = "pet_intent_router"
INTENTS = ("company-details", "tax-ids", "bank-details", "documents", "scan-quality", "after-you-send",
           "your-account", "other")
BUCKETS = 512
INPUTS = [str(i) for i in range(BUCKETS)]


def features(text: str) -> dict[str, float]:
    """Lowercase word unigrams and bigrams, hashed into 512 buckets, L2-normalised. Keys are sorted."""
    words = re.findall(r"\w+", text.lower())
    counts: dict[str, float] = {}
    for gram in words + [f"{a} {b}" for a, b in zip(words, words[1:])]:
        key = str(zlib.crc32(gram.encode("utf-8")) % BUCKETS)
        counts[key] = counts.get(key, 0.0) + 1.0
    norm = sum(v * v for v in counts.values()) ** 0.5
    return {k: counts[k] / norm for k in sorted(counts, key=int)} if norm else {}


def route(text: str) -> tuple[str, float] | None:
    """(intent, probability) of the best guess, or None when the model is not live."""
    card = cards.live(CARD)
    if card is None:
        return None
    probs = mlp_predict(card.params, features(text))
    best = max(range(len(INTENTS)), key=lambda i: probs[i])
    return INTENTS[best], round(probs[best], 3)
