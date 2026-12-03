"""PDFium has process-wide native state: its calls must not overlap between threads."""

from functools import wraps
from threading import RLock

_lock = RLock()


def serialized(function):
    """Keep a PDF operation, including handle cleanup, inside the shared reentrant lock."""
    @wraps(function)
    def call(*args, **kwargs):
        with _lock:
            return function(*args, **kwargs)
    return call
