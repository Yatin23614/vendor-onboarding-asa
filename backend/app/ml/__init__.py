"""The learned parts of the process. Ported from udyam-digital and retrained on this project's data.

One rule for every model here: it can flag, rank or ask a person to look. It never approves or
rejects a vendor; the rules in checks.py and decide.py do that. Heavy packages (numpy, LightGBM,
RapidOCR) are optional: each model checks `available(...)` and falls back when they are missing.
"""

import importlib.util
from functools import lru_cache


@lru_cache(maxsize=None)
def available(module: str) -> bool:
    return importlib.util.find_spec(module) is not None
