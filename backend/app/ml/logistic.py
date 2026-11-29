"""Plain-Python logistic regression (from udyam-digital), shared by the scan-quality check and the risk score."""

import math
import random


def sigmoid(z: float) -> float:
    return 1 / (1 + math.exp(-max(min(z, 30.0), -30.0)))


def fit_logistic(rows: list[tuple[dict[str, float], float]], l2: float, epochs: int, seed: int,
                 rate0: float = 0.1) -> tuple[dict[str, float], float]:
    """Stochastic gradient descent with a fixed seed, so the same rows always give the same weights.
    Each row is ({feature: value}, target 0/1). Returns (weights, bias)."""
    weights: dict[str, float] = {}
    bias = 0.0
    n = len(rows)
    order = list(range(n))
    rng = random.Random(seed)
    for epoch in range(epochs):
        rng.shuffle(order)
        rate = rate0 / (1 + epoch * 0.2)
        for i in order:
            values, target = rows[i]
            error = sigmoid(bias + sum(weights.get(k, 0.0) * x for k, x in values.items())) - target
            bias -= rate * error
            for k, x in values.items():
                w = weights.get(k, 0.0)
                weights[k] = w - rate * (error * x + l2 * w / n)
    return weights, bias
