"""Shared pieces of the verifier clients: the verdict, the HTTP client, the retry and the limit on parallel calls.

A verifier only reports facts about a business identifier. It never decides: the rules in checks.py do.
Only the identifier leaves the server, never a person's name, an email or a bank account number.
"""

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Literal

import httpx

Outcome = Literal["confirmed", "not_found", "unknown"]

TIMEOUT = 5.0
SLOT_WAIT = 2.0  # seconds to wait for a free slot before giving up with unknown
RETRY_PAUSE = 0.5  # seconds before the one retry
SLOTS = threading.BoundedSemaphore(4)  # at most 4 calls at once in this process


@dataclass
class Verdict:
    service: str
    key: str
    outcome: Outcome
    name: str | None = None
    status: str | None = None
    detail: dict = field(default_factory=dict)
    checked_at: str = ""


class Transient(Exception):
    """A timeout, a connection error, a 429 or a 5xx: worth one more try, then `unknown`."""


# What each service accepts as an identifier. Anything else is never sent (it also keeps the URL path safe).
KEY_FORMS = {
    "vies": re.compile(r"[A-Z]{2}[0-9A-Za-z+*.]{2,12}"),
    "companies_house": re.compile(r"[0-9A-Z]{8}"),
    "gleif": re.compile(r"[0-9A-Z]{20}"),
    "ifsc": re.compile(r"[A-Z]{4}0[0-9A-Z]{6}"),
}


def new_client() -> httpx.Client:
    # Like llm.py: default settings, so the outbound proxy and CA bundle come from the environment (trust_env).
    return httpx.Client(timeout=TIMEOUT)


def unknown(service: str, key: str, reason: str) -> Verdict:
    return Verdict(service, key, "unknown", detail={"reason": reason})


def get_json(response: httpx.Response):
    """The JSON body, or None when it isn't JSON."""
    try:
        return response.json()
    except ValueError:
        return None


def check_status(response: httpx.Response) -> None:
    if response.status_code == 429 or response.status_code >= 500:
        raise Transient(f"HTTP {response.status_code}")


def call_with_retry(fetch, service: str, key: str, client: httpx.Client) -> Verdict:
    """fetch(key, client), tried twice at most. Any failure is `unknown`, never an exception."""
    for attempt in (1, 2):
        try:
            return fetch(key, client)
        except (Transient, httpx.HTTPError) as error:
            reason = f"{type(error).__name__}: {error}"[:200]
            if attempt == 2:
                return unknown(service, key, reason)
            time.sleep(RETRY_PAUSE)
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as error:
            return unknown(service, key, f"unexpected answer ({type(error).__name__})")
        except Exception as error:  # a verifier must never break a run
            return unknown(service, key, f"unexpected error ({type(error).__name__})")
    return unknown(service, key, "no answer")
