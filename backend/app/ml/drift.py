"""Population stability index (from udyam-digital): how far live submissions have moved from the training data."""

import math

MIN_LIVE_ROWS = 30


def _edges(values: list[float], bins: int) -> list[float]:
    ordered = sorted(values)
    cuts = [ordered[min(len(ordered) - 1, int(len(ordered) * i / bins))] for i in range(1, bins)]
    return sorted(set(cuts))


def _shares(values: list[float], edges: list[float]) -> list[float]:
    counts = [0] * (len(edges) + 1)
    for v in values:
        counts[sum(1 for e in edges if v >= e)] += 1
    return [max(c / len(values), 1e-4) for c in counts]


def psi(expected: list[float], actual: list[float], bins: int = 10) -> float | None:
    if not expected or not actual:
        return None
    edges = _edges(expected, bins)
    e, a = _shares(expected, edges), _shares(actual, edges)
    return sum((ai - ei) * math.log(ai / ei) for ei, ai in zip(e, a))


def psi_shares(expected: dict[str, float], actual: list[str]) -> float | None:
    """PSI of live categories against the training shares of each category."""
    if not expected or not actual:
        return None
    values = set(expected) | set(actual)
    a = {v: max(actual.count(v) / len(actual), 1e-4) for v in values}
    e = {v: max(expected.get(v, 0.0), 1e-4) for v in values}
    return sum((a[v] - e[v]) * math.log(a[v] / e[v]) for v in values)


def drift_label(value: float | None, rows: int) -> str:
    """Plain words: under 0.1 stable, 0.1-0.25 watch, over 0.25 retrain."""
    if value is None or rows < MIN_LIVE_ROWS:
        return "not enough data"
    if value < 0.1:
        return "stable"
    return "watch" if value <= 0.25 else "retrain"



def outside_share(values: list[float], low: float, high: float) -> float:
    """Share of live values outside the range seen in training, where a model's output means little."""
    return sum(1 for v in values if v < low or v > high) / len(values) if values else 0.0
