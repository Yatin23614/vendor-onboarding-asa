"""Plain-Python multilayer perceptron: one hidden ReLU layer, sigmoid or softmax head.

No numpy. Inputs are sparse dicts and zero inputs are skipped in both passes. Weights come from
`random.Random(seed)`, so the same rows and seed always give the same params (JSON-safe lists)."""

import math
import random
from typing import Literal

from app.ml.logistic import sigmoid


def _forward(w1, b1, w2, b2, head, active):
    """active: list of (input index, value). Returns (hidden activations, outputs)."""
    pre = list(b1)
    for i, x in active:
        row = w1[i]
        for h in range(len(pre)):
            pre[h] += x * row[h]
    hid = [v if v > 0.0 else 0.0 for v in pre]
    z = list(b2)
    for h, a in enumerate(hid):
        if a:
            row = w2[h]
            for o in range(len(z)):
                z[o] += a * row[o]
    if head == "softmax":
        m = max(z)
        e = [math.exp(max(v - m, -30.0)) for v in z]
        s = sum(e)
        return hid, [v / s for v in e]
    return hid, [sigmoid(v) for v in z]


def fit_mlp(rows: list[tuple[dict[str, float], list[float]]], inputs: list[str], hidden: int, outputs: int,
            head: Literal["sigmoid", "softmax"], epochs: int, seed: int, l2: float = 1e-4,
            rate: float = 0.05) -> dict:
    """SGD with a shuffled order each epoch. Both heads use cross-entropy, so the output error is
    (prediction - target). Each row is ({feature: value}, targets of length `outputs`)."""
    rng = random.Random(seed)
    index = {name: i for i, name in enumerate(inputs)}
    w1 = [[rng.gauss(0.0, math.sqrt(2.0 / max(len(inputs), 1))) for _ in range(hidden)] for _ in inputs]
    w2 = [[rng.gauss(0.0, math.sqrt(2.0 / hidden)) for _ in range(outputs)] for _ in range(hidden)]
    b1 = [0.0] * hidden
    b2 = [0.0] * outputs
    sparse = [([(index[k], v) for k, v in x.items() if v and k in index], t) for x, t in rows]
    n = len(sparse)
    order = list(range(n))
    for _ in range(epochs):
        rng.shuffle(order)
        for r in order:
            active, target = sparse[r]
            hid, out = _forward(w1, b1, w2, b2, head, active)
            err = [out[o] - target[o] for o in range(outputs)]
            back = [0.0] * hidden
            for h in range(hidden):
                a = hid[h]
                row = w2[h]
                if a > 0.0:
                    back[h] = sum(row[o] * err[o] for o in range(outputs))
                    for o in range(outputs):
                        row[o] -= rate * (err[o] * a + l2 * row[o] / n)
            for o in range(outputs):
                b2[o] -= rate * err[o]
            for h in range(hidden):
                if hid[h] > 0.0:
                    b1[h] -= rate * back[h]
            for i, x in active:
                row = w1[i]
                for h in range(hidden):
                    if hid[h] > 0.0:
                        row[h] -= rate * (back[h] * x + l2 * row[h] / n)
    return {"inputs": list(inputs), "hidden": hidden, "head": head, "w1": w1, "b1": b1, "w2": w2, "b2": b2}


def mlp_predict(params: dict, x: dict[str, float]) -> list[float]:
    """Missing inputs count as 0; unknown keys are ignored."""
    index = {name: i for i, name in enumerate(params["inputs"])}
    active = [(index[k], v) for k, v in x.items() if v and k in index]
    return _forward(params["w1"], params["b1"], params["w2"], params["b2"], params["head"], active)[1]
