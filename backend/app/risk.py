"""Vendor risk score: how likely a reviewer is to find a real problem with this vendor.

Ported from udyam-digital's lead score (same recipe, new question): a logistic regression over facts
known when the submission arrives, trained on past onboardings (synthetic here), tested on later months
it never saw. A LightGBM challenger is trained on the same data; whichever scores better on the test
months is live and the other runs in shadow. Each score comes with the facts that raised it most.

The score never changes a decision. It orders the review queue so the riskiest vendors are looked at
first, and tells the reviewer where to look.
"""

import datetime
from pathlib import Path

from app import checks as rules
from app import ml
from app.ml import cards, shadow
from app.ml.logistic import sigmoid
from app.ml.metrics import platt

CARD = "vendor_risk"
CHALLENGER_CARD = "vendor_risk_challenger"
GROUPS = ("country", "category", "entity", "spend", "age", "email", "bank_abroad", "scanned", "website")
FREE_MAIL = rules.FREE_MAIL
MIN_REASON_PUSH = 0.15  # log-odds; smaller pushes are noise, not reasons a reviewer can act on

LABELS = {
    "age=<6m": "Company is less than 6 months old",
    "age=6-24m": "Company is 6-24 months old",
    "age=unknown": "Company age unknown (no incorporation date)",
    "bank_abroad=yes": "Bank account is outside the vendor's country",
    "email=free": "Uses a free email address",
    "website=no": "No company website",
    "spend=250k+": "Expected spend over $250,000 a year",
    "spend=100-250k": "Expected spend $100,000-250,000 a year",
    "scanned=yes": "Sent scanned documents rather than originals",
    "entity=sole_proprietor": "Sole proprietor",
    "entity=partnership": "Partnership",
    "category=logistics": "Logistics vendor",
    "category=facilities": "Works on our sites",
}


def _spend_band(spend) -> str:
    spend = spend or 0
    return "<25k" if spend < 25_000 else "25-100k" if spend < 100_000 else "100-250k" if spend < 250_000 else "250k+"


def _age_band(days) -> str:
    if days is None:
        return "unknown"
    return "<6m" if days < 183 else "6-24m" if days < 730 else "2y+"


def facts(sub: dict, docs: dict, today: datetime.date) -> dict:
    """The facts the model sees, from the submission and what was read from its documents."""
    inc = ((docs.get("incorporation_certificate") or {}).get("extraction") or {}).get("fields", {})
    try:
        age = (today - datetime.date.fromisoformat(inc["incorporation_date"])).days
    except (KeyError, ValueError, TypeError):
        age = None
    country = rules.get(sub, "company.country") or "unknown"
    bank_country = (rules.get(sub, "bank.bank_country") or "").upper()
    iban = rules.get(sub, "bank.iban")
    if iban:
        bank_country = iban.replace(" ", "").upper()[:2]
    email = (rules.get(sub, "contact.email") or "").rpartition("@")[2].lower()
    scanned = any((d.get("extraction") or {}).get("scan") for d in docs.values())
    return {
        "country": country,
        "category": rules.get(sub, "category") or "unknown",
        "entity": rules.get(sub, "company.entity_type") or "unknown",
        "spend": _spend_band(rules.get(sub, "annual_spend_usd")),
        "age": _age_band(age),
        "email": "free" if email in FREE_MAIL else "company",
        "bank_abroad": "yes" if bank_country and bank_country != country else "no",
        "scanned": "yes" if scanned else "no",
        "website": "yes" if rules.get(sub, "company.website") else "no",
    }


def features(f: dict) -> list[str]:
    return [f"{g}={f[g]}" for g in GROUPS]


def label(key: str) -> str:
    if key in LABELS:
        return LABELS[key]
    group, _, value = key.partition("=")
    return f"{group.replace('_', ' ').capitalize()}: {value.replace('_', ' ')}"


class LogisticRisk:
    kind = "logistic"

    def __init__(self, weights: dict, bias: float):
        self.weights, self.bias = weights, bias

    def raw(self, f: dict) -> float:
        return sigmoid(self.bias + sum(self.weights.get(k, 0.0) for k in features(f)))

    def contributions(self, f: dict) -> dict[str, float]:
        return {k: self.weights.get(k, 0.0) for k in features(f)}


class GbmRisk:
    kind = "lightgbm"

    def __init__(self, model_file: Path, columns: list[str]):
        import lightgbm

        self.booster = lightgbm.Booster(model_file=str(model_file))
        self.columns = columns

    def _row(self, f: dict):
        import numpy

        keys = set(features(f))
        return numpy.array([[1.0 if c in keys else 0.0 for c in self.columns]])

    def raw(self, f: dict) -> float:
        return float(self.booster.predict(self._row(f))[0])

    def contributions(self, f: dict) -> dict[str, float]:
        """SHAP values per present feature (LightGBM's own pred_contrib)."""
        values = self.booster.predict(self._row(f), pred_contrib=True)[0]
        keys = set(features(f))
        return {c: float(v) for c, v in zip(self.columns, values[:-1]) if c in keys}


def _load(card: cards.Card | None):
    if card is None:
        return None
    p = card.params
    if card.kind == "logistic":
        return LogisticRisk(p["weights"], p["bias"])
    if card.kind == "lightgbm" and ml.available("lightgbm"):
        return GbmRisk(cards.MODELS / p["model_file"], p["columns"])
    return None


def _calibrated(model, card: cards.Card, f: dict) -> float:
    a, b = card.params.get("platt", (1.0, 0.0))
    return platt(model.raw(f), a, b)


def score(sub: dict, docs: dict, run_id: str, today: datetime.date) -> dict | None:
    card, challenger_card = cards.live(CARD), cards.load_card(CHALLENGER_CARD)
    model, challenger = _load(card), _load(challenger_card)
    fallback = False
    if model is None and challenger is not None:
        # The live model's package is missing here (e.g. LightGBM not installed): use the challenger.
        card, model, challenger, fallback = challenger_card, challenger, None, True
    if model is None:
        return None
    f = facts(sub, docs, today)
    chance = _calibrated(model, card, f)
    bands = card.params.get("bands", {"high": 0.2, "medium": 0.1})
    band = "high" if chance >= bands["high"] else "medium" if chance >= bands["medium"] else "low"
    raising = sorted(((k, v) for k, v in model.contributions(f).items() if v >= MIN_REASON_PUSH),
                     key=lambda kv: -kv[1])
    result = {"chance": round(chance, 3), "band": band, "model": model.kind, "fallback": fallback, "facts": f,
              "reasons": [label(k) for k, _ in raising[:3]], "base_rate": card.metrics.get("base_rate")}
    if challenger is not None and challenger_card.status == "shadow":
        shadow.record(CARD, run_id, round(chance, 3), round(_calibrated(challenger, challenger_card, f), 3))
    return result


def train_shares(rows: list[dict]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for g in GROUPS:
        values = [r[g] for r in rows]
        out[g] = {v: values.count(v) / len(values) for v in sorted(set(values))}
    return out
