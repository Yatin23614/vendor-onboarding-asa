"""How models are scored on data they never saw."""

import math

from app.ml.logistic import fit_logistic, sigmoid


def auc(scores: list[float], labels: list[bool]) -> float:
    """Chance that a random positive scores above a random negative (ties count half)."""
    order = sorted(range(len(scores)), key=lambda i: scores[i])
    ranks = [0.0] * len(scores)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and scores[order[j + 1]] == scores[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    positives = sum(labels)
    negatives = len(labels) - positives
    if not positives or not negatives:
        return 0.5
    rank_sum = sum(r for r, positive in zip(ranks, labels) if positive)
    return (rank_sum - positives * (positives + 1) / 2) / (positives * negatives)


def brier(scores: list[float], labels: list[bool]) -> float:
    return sum((s - y) ** 2 for s, y in zip(scores, labels)) / len(scores)


def fit_platt(scores: list[float], labels: list[bool]) -> tuple[float, float]:
    """Calibration: chance = sigmoid(a * logit(score) + b). Never changes the order of scores."""
    rows = [({"x": _logit(s)}, 1.0 if y else 0.0) for s, y in zip(scores, labels)]
    weights, bias = fit_logistic(rows, l2=0.1, epochs=60, seed=0, rate0=0.05)
    return weights.get("x", 1.0), bias


def platt(score: float, a: float, b: float) -> float:
    return sigmoid(a * _logit(score) + b)


def _logit(p: float) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def f1_threshold(scored: list[tuple[float, bool]], steps=range(50, 100), scale: float = 100) -> tuple[float, float]:
    """The threshold with the best F1 (ties: the stricter one)."""
    best = (steps[0] / scale, 0.0)
    for step in steps:
        t = step / scale
        tp = sum(s >= t and y for s, y in scored)
        fp = sum(s >= t and not y for s, y in scored)
        fn = sum(s < t and y for s, y in scored)
        f1 = 2 * tp / (2 * tp + fp + fn) if tp else 0.0
        if f1 >= best[1]:
            best = (t, f1)
    return best
