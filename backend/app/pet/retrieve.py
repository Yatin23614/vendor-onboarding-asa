"""BM25 search over the help chunks. Plain Python, no model, same answer every time.

Ties are broken by chunk id. Scores under PET_MIN_SCORE mean "Pip doesn't know that one"."""

import math
import re
from collections import Counter
from functools import lru_cache

from app.pet.helpdocs import Chunk, chunks

K1, B = 1.5, 0.75
PET_MIN_SCORE = 1.0
BOOST = 1.5
STOP = frozenset("""a an and are as at be but by can could do does for from had has have how i if in is it its
me my of on or our so than that the their then there these they this to up was we what when where which who
why will with would you your am been being did get got just please should us tell show now reveal joke""".split())


def stem(word: str) -> str:
    """A light plural/ending trim so "needed", "needs" and "need" meet. Same result every time."""
    for ending in ("ing", "ed", "es", "s"):
        if word.endswith(ending) and len(word) - len(ending) >= 4:
            return word[: -len(ending)]
    return word


def tokens(text: str) -> list[str]:
    return [stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) > 1]


@lru_cache(maxsize=1)
def _index():
    docs = chunks()
    # The heading counts twice: it is the question a vendor would type.
    terms = [Counter(tokens(c.title) * 2 + tokens(c.text)) for c in docs]
    df = Counter(t for tf in terms for t in tf)
    avg = sum(sum(tf.values()) for tf in terms) / len(terms)
    return docs, terms, df, avg


def search(question: str, k: int = 3, boost_page: str | None = None) -> list[tuple[Chunk, float]]:
    docs, terms, df, avg = _index()
    query = set(tokens(question))
    need = 2 if len(query) >= 3 else 1  # a longer question must match at least 2 different words
    scored = []
    for chunk, tf in zip(docs, terms):
        length = sum(tf.values())
        score, matched = 0.0, 0
        for t in query:
            if t in tf:
                matched += 1
                idf = math.log(1 + (len(docs) - df[t] + 0.5) / (df[t] + 0.5))
                score += idf * tf[t] * (K1 + 1) / (tf[t] + K1 * (1 - B + B * length / avg))
        if boost_page and chunk.page == boost_page:
            score *= BOOST
        if matched >= need and score >= PET_MIN_SCORE:
            scored.append((chunk, score))
    scored.sort(key=lambda cs: (-cs[1], cs[0].id))
    return scored[:k]
