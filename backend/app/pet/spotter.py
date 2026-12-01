"""Pip's problem spotter: one small network, five outputs (one per step of the form).

It can only say "this step often needs a correction". It cannot approve, reject or explain; the hints
that say what to fix come from the form rules (steps.rule_hints)."""

from app.ml import cards
from app.ml.mlp import mlp_predict
from app.pet import steps

CARD = "pet_problem_spotter"
WARN_AT = 0.5


def chance(step: str, form: dict) -> float | None:
    """The chance that `step` needs a correction, or None when the model is not live."""
    card = cards.live(CARD)
    if card is None or step not in steps.STEPS:
        return None
    out = mlp_predict(card.params, steps.all_features(form))
    return round(out[steps.STEPS.index(step)], 3)
