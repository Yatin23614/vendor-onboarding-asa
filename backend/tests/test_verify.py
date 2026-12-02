"""The four free-data clients, against httpx.MockTransport. Normal tests never touch the real services."""

import json
import os

import httpx
import pytest

from app import db, verify
from app.verify import base


@pytest.fixture(autouse=True)
def live_mode(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "live")
    monkeypatch.setattr(base, "RETRY_PAUSE", 0)
    verify._last.clear()


def serve(monkeypatch, handler):
    """Route every verifier call to `handler(request)`; returns the list of requests seen."""
    seen = []

    def wrapped(request):
        seen.append(request)
        return handler(request)

    monkeypatch.setattr(base, "new_client", lambda: httpx.Client(transport=httpx.MockTransport(wrapped), timeout=5))
    return seen


def reply(status=200, body=None):
    return lambda request: httpx.Response(status, json=body if body is not None else {})


# ---------------------------------------------------------------- mode

def test_mode_defaults(monkeypatch):
    monkeypatch.delenv("VO_VERIFIERS")
    monkeypatch.delenv("VO_DEMO_USERS", raising=False)
    assert verify.mode() == "off"  # VO_LLM=off in tests
    monkeypatch.setenv("VO_LLM", "gemini")
    assert verify.mode() == "live"
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    assert verify.mode() == "fake"


def test_mode_auto_order(monkeypatch):
    """An explicit VO_VERIFIERS wins; empty means unset; then off with VO_LLM=off, fake in demo mode, else live."""
    monkeypatch.setenv("VO_VERIFIERS", "")  # docker-compose passes ${VO_VERIFIERS:-}: empty is "choose for me"
    monkeypatch.delenv("VO_DEMO_USERS", raising=False)
    monkeypatch.setenv("VO_LLM", "off")
    assert verify.mode() == "off"
    monkeypatch.setenv("VO_DEMO_USERS", "1")
    assert verify.mode() == "off"  # no LLM means a test or offline run: still off
    monkeypatch.setenv("VO_LLM", "gemini")
    assert verify.mode() == "fake"
    monkeypatch.setenv("VO_VERIFIERS", "  ")
    assert verify.mode() == "fake"
    monkeypatch.setenv("VO_DEMO_USERS", "0")
    assert verify.mode() == "live"
    monkeypatch.setenv("VO_DEMO_USERS", "1")
    monkeypatch.setenv("VO_VERIFIERS", "live")
    assert verify.mode() == "live"


def test_off_mode_makes_no_calls(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "off")

    def boom(request):
        raise AssertionError("a call was made")

    serve(monkeypatch, boom)
    assert verify.lookup("vies", "DE123456789").outcome == "unknown"


# ---------------------------------------------------------------- VIES

def test_vies_valid_is_confirmed_with_name(monkeypatch):
    serve(monkeypatch, reply(body={"valid": True, "name": "Beispiel GmbH", "address": "x"}))
    v = verify.lookup("vies", "DE123456789")
    assert (v.outcome, v.name) == ("confirmed", "Beispiel GmbH")


def test_vies_dashes_mean_no_name(monkeypatch):
    serve(monkeypatch, reply(body={"valid": True, "name": "---"}))
    v = verify.lookup("vies", "DE123456789")
    assert (v.outcome, v.name) == ("confirmed", None)


def test_vies_invalid_is_not_found(monkeypatch):
    serve(monkeypatch, reply(body={"valid": False}))
    assert verify.lookup("vies", "DE123456789").outcome == "not_found"


@pytest.mark.parametrize("code", ["MS_UNAVAILABLE", "MS_MAX_CONCURRENT_REQ", "SERVICE_UNAVAILABLE", "TIMEOUT",
                                  "GLOBAL_MAX_CONCURRENT_REQ"])
@pytest.mark.parametrize("status", [200, 500])
def test_vies_member_state_errors_are_unknown(monkeypatch, code, status):
    serve(monkeypatch, reply(status, {"errorWrappers": [{"error": code, "message": "x"}]}))
    assert verify.lookup("vies", "DE123456789").outcome == "unknown"


def test_vies_user_error_and_action_failed_are_unknown(monkeypatch):
    serve(monkeypatch, reply(body={"userError": "MS_UNAVAILABLE"}))
    assert verify.lookup("vies", "DE123456789").outcome == "unknown"
    serve(monkeypatch, reply(body={"actionSucceed": False, "valid": False}))
    assert verify.lookup("vies", "DE123456781").outcome == "unknown"


def test_vies_splits_country_and_number(monkeypatch):
    seen = serve(monkeypatch, reply(body={"valid": True}))
    verify.lookup("vies", "DE123456789")
    assert seen[0].method == "POST" and seen[0].url.path.endswith("/check-vat-number")
    assert json.loads(seen[0].content) == {"countryCode": "DE", "vatNumber": "123456789"}


# ---------------------------------------------------------------- Companies House

def test_companies_house_mapping(monkeypatch):
    serve(monkeypatch, reply(body={"company_name": "EXAMPLE LTD", "company_status": "active"}))
    v = verify.lookup("companies_house", "00000006")
    assert (v.outcome, v.name, v.status) == ("confirmed", "EXAMPLE LTD", "active")
    serve(monkeypatch, reply(404))
    assert verify.lookup("companies_house", "00000007").outcome == "not_found"


@pytest.mark.parametrize("status", [400, 401, 403, 429, 500, 503])
def test_companies_house_trouble_is_unknown(monkeypatch, status):
    serve(monkeypatch, reply(status))
    assert verify.lookup("companies_house", "00000006").outcome == "unknown"


def test_companies_house_sends_no_auth_header(monkeypatch):
    seen = serve(monkeypatch, reply(body={"company_name": "X", "company_status": "active"}))
    verify.lookup("companies_house", "00000006")
    assert "authorization" not in seen[0].headers
    assert seen[0].url.path == "/company/00000006"


# ---------------------------------------------------------------- GLEIF

def test_gleif_mapping(monkeypatch):
    body = {"data": {"attributes": {"entity": {"legalName": {"name": "Example AG"}},
                                    "registration": {"status": "ISSUED"}}}}
    serve(monkeypatch, reply(body=body))
    v = verify.lookup("gleif", "5493001KJTIIGC8Y1R12")
    assert (v.outcome, v.name, v.status) == ("confirmed", "Example AG", "ISSUED")
    serve(monkeypatch, reply(404))
    assert verify.lookup("gleif", "5493001KJTIIGC8Y1R13").outcome == "not_found"


def test_gleif_odd_json_is_unknown(monkeypatch):
    serve(monkeypatch, reply(body={"data": {}}))
    assert verify.lookup("gleif", "5493001KJTIIGC8Y1R12").outcome == "unknown"


# ---------------------------------------------------------------- IFSC

def test_ifsc_mapping(monkeypatch):
    serve(monkeypatch, reply(body={"BANK": "HDFC Bank", "BRANCH": "Example Branch", "ADDRESS": "x"}))
    v = verify.lookup("ifsc", "HDFC0CAGSBK")
    assert (v.outcome, v.name) == ("confirmed", "HDFC Bank – Example Branch")
    serve(monkeypatch, reply(404))
    assert verify.lookup("ifsc", "HDFC0XXXXXX").outcome == "not_found"


# ---------------------------------------------------------------- anything else

def test_timeout_connection_error_and_bad_json_are_unknown(monkeypatch):
    def timeout(request):
        raise httpx.ReadTimeout("slow")

    serve(monkeypatch, timeout)
    assert verify.lookup("ifsc", "HDFC0CAGSBK").outcome == "unknown"

    def down(request):
        raise httpx.ConnectError("no route")

    serve(monkeypatch, down)
    assert verify.lookup("ifsc", "HDFC0CAGSBK").outcome == "unknown"

    serve(monkeypatch, lambda r: httpx.Response(200, text="<html>not json</html>"))
    for service, key in [("ifsc", "HDFC0CAGSBK"), ("gleif", "5493001KJTIIGC8Y1R12"),
                         ("companies_house", "00000006"), ("vies", "DE123456789")]:
        assert verify.lookup(service, key).outcome == "unknown"
    serve(monkeypatch, reply(body=["not", "an", "object"]))
    assert verify.lookup("ifsc", "HDFC0CAGSBK").outcome == "unknown"


def test_retry_once_then_unknown(monkeypatch):
    seen = serve(monkeypatch, reply(503))
    assert verify.lookup("ifsc", "HDFC0CAGSBK").outcome == "unknown"
    assert len(seen) == 2


def test_retry_recovers(monkeypatch):
    answers = iter([httpx.Response(503), httpx.Response(200, json={"BANK": "B", "BRANCH": "R"})])
    seen = serve(monkeypatch, lambda r: next(answers))
    assert verify.lookup("ifsc", "HDFC0CAGSBK").outcome == "confirmed"
    assert len(seen) == 2


def test_a_missing_record_is_not_retried(monkeypatch):
    seen = serve(monkeypatch, reply(404))
    verify.lookup("ifsc", "HDFC0XXXXXX")
    assert len(seen) == 1


# ---------------------------------------------------------------- cache

def test_unknown_is_never_cached(monkeypatch):
    seen = serve(monkeypatch, reply(401))
    verify.lookup("companies_house", "00000006")
    verify.lookup("companies_house", "00000006")
    assert len(seen) == 2
    assert db.conn().execute("SELECT COUNT(*) AS n FROM verifications").fetchone()["n"] == 0


def test_confirmed_is_cached_24h(monkeypatch):
    seen = serve(monkeypatch, reply(body={"BANK": "B", "BRANCH": "R"}))
    first = verify.lookup("ifsc", "HDFC0CAGSBK")
    again = verify.lookup("ifsc", "HDFC0CAGSBK")
    assert len(seen) == 1 and again.name == first.name == "B – R"
    import datetime
    later = (datetime.datetime.fromisoformat(first.checked_at) + datetime.timedelta(hours=25)).isoformat()
    monkeypatch.setattr(db, "now", lambda: later)
    verify.lookup("ifsc", "HDFC0CAGSBK")
    assert len(seen) == 2
    rows = db.conn().execute("SELECT * FROM verifications").fetchall()
    assert len(rows) == 1 and rows[0]["checked_at"] == later  # the upsert replaced the old row


def test_not_found_is_cached_too(monkeypatch):
    seen = serve(monkeypatch, reply(404))
    verify.lookup("ifsc", "HDFC0XXXXXX")
    assert verify.lookup("ifsc", "HDFC0XXXXXX").outcome == "not_found"
    assert len(seen) == 1


# ---------------------------------------------------------------- privacy and shape

def test_only_the_identifier_is_sent(monkeypatch):
    seen = serve(monkeypatch, reply(body={"valid": True}))
    verify.lookup("vies", "DE123456789")
    assert json.loads(seen[0].content) == {"countryCode": "DE", "vatNumber": "123456789"}
    assert not seen[0].url.query
    for service, key, path in [("gleif", "5493001KJTIIGC8Y1R12", "/api/v1/lei-records/5493001KJTIIGC8Y1R12"),
                               ("ifsc", "HDFC0CAGSBK", "/HDFC0CAGSBK"),
                               ("companies_house", "00000006", "/company/00000006")]:
        seen.clear()
        verify.lookup(service, key)
        assert seen[0].url.path == path and not seen[0].url.query and not seen[0].content
        assert set(seen[0].headers) <= {"host", "accept", "accept-encoding", "connection", "user-agent"}


def test_a_malformed_key_is_never_sent(monkeypatch):
    seen = serve(monkeypatch, reply(body={"valid": True}))
    for service, key in [("ifsc", "../../etc/passwd"), ("gleif", "short"), ("vies", "1"), ("companies_house", "a/b")]:
        assert verify.lookup(service, key).outcome == "unknown"
    assert seen == []


def test_fake_mode(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    assert verify.lookup("vies", "NF123456789").outcome == "not_found"
    assert verify.lookup("vies", "DE123456000").outcome == "not_found"
    assert verify.lookup("ifsc", "DOWN0000001").outcome == "unknown"
    ok = verify.lookup("ifsc", "HDFC0CAGSBK")
    assert (ok.outcome, ok.name) == ("confirmed", "HDFC Bank – Example Branch")
    assert verify.lookup("gleif", "5493001KJTIIGC8Y1R99").name is None


def test_last_outcomes(monkeypatch):
    assert verify.last_outcomes()["ifsc"] == {"outcome": None, "at": None}
    serve(monkeypatch, reply(404))
    verify.lookup("ifsc", "HDFC0XXXXXX")
    serve(monkeypatch, reply(503))
    verify.lookup("gleif", "5493001KJTIIGC8Y1R12")
    out = verify.last_outcomes()
    assert out["ifsc"]["outcome"] == "not_found" and out["gleif"]["outcome"] == "unknown"
    assert out["gleif"]["at"]
    verify._last.clear()  # a fresh process still knows the stored ones
    assert verify.last_outcomes()["ifsc"]["outcome"] == "not_found"


def test_a_fifth_call_waits_briefly_then_is_unknown(monkeypatch):
    seen = serve(monkeypatch, reply(body={"BANK": "B", "BRANCH": "R"}))
    monkeypatch.setattr(base, "SLOT_WAIT", 0.05)
    for _ in range(4):
        assert base.SLOTS.acquire(timeout=1)
    try:
        v = verify.lookup("ifsc", "HDFC0CAGSBK")
    finally:
        for _ in range(4):
            base.SLOTS.release()
    assert v.outcome == "unknown" and v.detail["reason"] == "busy" and seen == []
    assert db.conn().execute("SELECT COUNT(*) AS n FROM verifications").fetchone()["n"] == 0
    assert verify.lookup("ifsc", "HDFC0CAGSBK").outcome == "confirmed"  # slots are free again


def test_a_slot_is_released_after_a_failure(monkeypatch):
    def boom(request):
        raise RuntimeError("odd")

    serve(monkeypatch, boom)
    for _ in range(6):
        assert verify.lookup("ifsc", "HDFC0CAGSBK").outcome == "unknown"


@pytest.mark.parametrize("service,key", [("companies_house", "00000006"),
                                         ("gleif", "5493001KJTIIGC8Y1R12")])
def test_timeout_and_429_make_exactly_two_calls(monkeypatch, service, key):
    def timeout(request):
        raise httpx.ReadTimeout("slow")

    seen = serve(monkeypatch, timeout)
    assert verify.lookup(service, key).outcome == "unknown" and len(seen) == 2
    seen = serve(monkeypatch, reply(429))
    assert verify.lookup(service, key).outcome == "unknown" and len(seen) == 2


def test_vies_empty_body_is_unknown(monkeypatch):
    serve(monkeypatch, reply(body={}))
    assert verify.lookup("vies", "DE123456789").outcome == "unknown"


def test_vies_valid_and_invalid_user_errors_are_not_failures(monkeypatch):
    serve(monkeypatch, reply(body={"userError": "VALID", "valid": True, "name": "A GmbH"}))
    assert verify.lookup("vies", "DE123456789").outcome == "confirmed"
    serve(monkeypatch, reply(body={"userError": "INVALID", "valid": False}))
    assert verify.lookup("vies", "DE123456781").outcome == "not_found"


def test_gleif_without_a_legal_name_is_unknown(monkeypatch):
    body = {"data": {"attributes": {"entity": {"legalName": {"name": ""}}, "registration": {"status": "ISSUED"}}}}
    serve(monkeypatch, reply(body=body))
    assert verify.lookup("gleif", "5493001KJTIIGC8Y1R12").outcome == "unknown"


# ---------------------------------------------------------------- live (skipped unless VO_LIVE_TESTS=1)

@pytest.mark.live
@pytest.mark.skipif(os.environ.get("VO_LIVE_TESTS") != "1", reason="set VO_LIVE_TESTS=1 to call the real services")
def test_live_smoke(monkeypatch):
    from app.verify import vies
    monkeypatch.setattr(vies, "URL", vies.URL.replace("check-vat-number", "check-vat-test-service"))
    assert verify.lookup("vies", "DE100").outcome == "confirmed"
    assert verify.lookup("ifsc", "HDFC0CAGSBK").outcome == "confirmed"
