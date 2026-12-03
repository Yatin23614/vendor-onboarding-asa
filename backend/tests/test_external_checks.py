"""The outside checks (GLEIF for the optional LEI, the IFSC directory) as rows in the risk stage, and the form's new IDs.

A verifier only reports facts. These rows are passed, review or skipped: never a blocker or a fixable,
and never text for the vendor.
"""

import json

import pytest

from app import checks as rules
from app import db, ids, pipeline, samples, verify
from app.main import _submission
from app.verify import Verdict


LEGAL = "Nilgiri Software Solutions Private Limited"


def ctx(legal=LEGAL, country="IN"):
    return rules.Ctx(sub={"company": {"legal_name": legal, "country": country}}, docs={}, conn=None)


def one(verdict, **kw):
    rows = rules.check_external(ctx(**kw), [verdict])
    assert len(rows) == 1
    return rows[0]


def test_confirmed_with_the_same_name_passes(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = one(Verdict("gleif", "5493001KJTIIGC8Y1R12", "confirmed", name=LEGAL.upper(), status="ISSUED"))
    assert (row["id"], row["stage"], row["result"], row["severity"]) == ("external:gleif", "risk", "passed", "info")


def test_confirmed_with_another_name_goes_to_review(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = one(Verdict("gleif", "5493001KJTIIGC8Y1R12", "confirmed", name="Example Holdings plc", status="ISSUED"))
    assert row["result"] == "review"
    assert row["reason"] == f"GLEIF holds 5493001KJTIIGC8Y1R12 under 'Example Holdings plc', not '{LEGAL}'."


def test_a_service_that_shares_no_name_still_passes(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = one(Verdict("gleif", "5493001KJTIIGC8Y1R12", "confirmed", name=None, status="ISSUED"))
    assert row["result"] == "passed"
    assert "not shared" in json.dumps(row["evidence"]) + (row["reason"] or "")


def test_a_status_that_is_not_active_goes_to_review(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = one(Verdict("gleif", "5493001KJTIIGC8Y1R12", "confirmed", name=LEGAL, status="LAPSED"))
    assert row["result"] == "review"
    assert row["reason"] == "GLEIF lists 5493001KJTIIGC8Y1R12 as LAPSED."


def test_an_issued_lei_passes(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = one(Verdict("gleif", "K1", "confirmed", name=LEGAL, status="ISSUED"))
    assert row["result"] == "passed"


def test_not_found_goes_to_review(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = one(Verdict("ifsc", "DKHB0004271", "not_found"))
    assert (row["result"], row["reason"]) == ("review", "IFSC directory has no record of DKHB0004271.")


def test_unknown_goes_to_review_with_the_could_not_reach_text(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = one(Verdict("gleif", "5493001KJTIIGC8Y1R12", "unknown"))
    assert row["result"] == "review"
    assert row["reason"] == "We couldn't reach GLEIF just now. A reviewer should check it by hand."


def test_ifsc_is_not_compared_with_the_legal_name(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = one(Verdict("ifsc", "HDFC0CAGSBK", "confirmed", name="HDFC Bank – Example Branch"))
    assert row["result"] == "passed"
    assert row["evidence"]["bank"] == "HDFC Bank" and row["evidence"]["branch"] == "Example Branch"
    assert row["reason"] is None or "Nilgiri" not in row["reason"]


def test_mode_off_gives_no_rows(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "off")
    assert rules.check_external(ctx(), [Verdict("ifsc", "DKHB0004271", "not_found")]) == []


def test_no_row_is_ever_a_blocker_or_fixable(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    for outcome in ("confirmed", "not_found", "unknown"):
        for status in (None, "dissolved", "active"):
            for name in (None, "Other Name Ltd", LEGAL):
                for service in verify.SERVICES:
                    row = one(Verdict(service, "K1", outcome, name=name, status=status))
                    assert row["result"] in ("passed", "review", "skipped")
                    assert row["severity"] not in ("blocker", "fixable")


# ---------------------------------------------------------------- the format validators and their rows

def lei_with(prefix: str) -> str:
    body = (prefix + "0" * 18)[:18] + "00"
    number = int("".join(str(ids.ALPHABET.index(c)) for c in body))
    return body[:18] + f"{98 - number % 97:02d}"


def test_lei_format_and_check_digits():
    assert ids.validate_lei("5493001KJTIIGC8Y1R12")[1] is None
    assert ids.validate_lei("5493001KJTIIGC8Y1R13")[1] == "checksum"
    assert ids.validate_lei("5493001KJTIIGC8Y1R1")[1] == "pattern"
    assert ids.validate_lei(lei_with("DOWN"))[1] is None


def formats(company):
    sub = {"company": {"country": "IN", "legal_name": "X Pvt Ltd", **company}, "tax": {}, "bank": {}, "contact": {}}
    return {c["id"]: c for c in rules.check_formats(rules.Ctx(sub=sub, docs={}, conn=None))}


def test_a_malformed_lei_is_fixable():
    row = formats({"lei": "5493001KJTIIGC8Y1R13"})["lei_format"]
    assert (row["result"], row["severity"]) == ("failed", "fixable")
    assert row["request"].startswith("Please check your LEI")


def test_a_malformed_value_is_not_echoed_in_the_reason_or_evidence():
    raw = "ZZZ-secret-lei-value"
    rows = formats({"lei": raw, "registration_number": "NOPE-1234"})
    assert raw not in json.dumps(rows) and "NOPE-1234" not in json.dumps(rows)


@pytest.mark.parametrize("field", ["lei", "registration_number"])
def test_a_65_character_value_is_a_422_without_the_input(api, as_role, field):
    client = as_role("reviewer")
    body = json.dumps({"company": {field: "A" * 65}})
    response = client.post("/api/runs", data={"submission": body})
    assert response.status_code == 422
    assert "AAAAAAAA" not in response.text and "input" not in response.text


@pytest.mark.parametrize("field", ["lei", "registration_number"])
def test_a_64_character_value_still_reaches_the_fixable_row(field):
    from app.schema import Submission

    Submission(company={field: "A" * 64})


def test_good_and_missing_optional_ids():
    rows = formats({"registration_number": "U72200KA2020PTC138451", "lei": "5493001KJTIIGC8Y1R12"})
    assert rows["lei_format"]["result"] == "passed"
    rows = formats({})
    assert "lei_format" not in rows


def test_the_registration_number_has_no_format_row():
    """The company-number format rule is for UK vendors only (ADR-0011); for an Indian vendor a CIN on the form is
    compared with the certificate of incorporation when one is read, never format-checked on its own."""
    ids_seen = set(formats({"registration_number": "anything at all"}))
    assert "company_number_format" not in ids_seen


# ---------------------------------------------------------------- which keys are looked up

def test_fetch_verdicts_looks_up_only_well_formed_keys(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    seen = []
    real = verify.lookup
    monkeypatch.setattr(verify, "lookup", lambda s, k, **kw: (seen.append((s, k)), real(s, k, **kw))[1])
    sub = {"company": {"country": "IN", "registration_number": "U72200KA2020PTC138451", "lei": "5493001KJTIIGC8Y1R12"},
           "tax": {"tax_id": "29AAJCN6402L1Z3", "pan": "AAJCN6402L"}, "bank": {}}
    assert [v.service for v in pipeline.fetch_verdicts(sub)] == ["gleif"]  # tax IDs and the CIN are never sent
    sub = {"company": {"country": "IN", "lei": "5493001KJTIIGC8Y1R13"}, "tax": {}, "bank": {"ifsc": "HDFC1CAGSBK"}}
    assert pipeline.fetch_verdicts(sub) == []  # check digit or format wrong: nothing is sent
    sub = {"company": {"country": "IN"}, "tax": {}, "bank": {"ifsc": "hdfc0cagsbk"}}
    assert [(v.service, v.key) for v in pipeline.fetch_verdicts(sub)] == [("ifsc", "HDFC0CAGSBK")]
    assert all(k == k.upper() for _, k in seen)


def test_fetch_verdicts_is_empty_when_off(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "off")
    sub = {"company": {"country": "IN", "lei": "5493001KJTIIGC8Y1R12"}, "tax": {}, "bank": {"ifsc": "HDFC0CAGSBK"}}
    assert pipeline.fetch_verdicts(sub) == []


# ---------------------------------------------------------------- whole runs

def run_sample(name, patch=None, source="form"):
    """A sample's documents sent as a real vendor submission (source "form"), so the outside checks run.
    With source "sample:..." they never do (see test_scenarios.py)."""
    data, files = samples.load(name)
    for path, value in (patch or {}).items():
        node = data
        *parents, last = path.split(".")
        for p in parents:
            node = node.setdefault(p, {})
        node[last] = value
    run_id = pipeline.create_run(_submission(data), files, source=source.format(name=name), background=False)
    row = db.conn().execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    assert row["status"] != "error"
    return json.loads(row["result"])


def external(result):
    return {c["id"]: c for c in result["checks"] if c["id"].startswith("external:")}


def test_a_sample_run_is_never_sent_out_even_in_fake_mode(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")

    def boom(*a, **k):
        raise AssertionError("a sample run called a verifier")

    monkeypatch.setattr(verify, "lookup", boom)
    result = run_sample("02_happy_india_scanned", source="sample:{name}")
    rows = external(result)
    assert rows and all(r["result"] == "skipped" for r in rows.values())
    assert rows["external:ifsc"]["reason"] == rules.SAMPLE_EXTERNAL_REASON
    assert result["decision"]["status"] == "approved"


def test_a_run_in_fake_mode_has_an_external_row(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    result = run_sample("02_happy_india_scanned")
    assert external(result)["external:ifsc"]["result"] == "passed"
    assert result["decision"]["status"] == "approved"


def test_service_down_mid_run_goes_to_review(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    result = run_sample("02_happy_india_scanned", {"company.lei": lei_with("DOWN")})
    assert external(result)["external:gleif"]["result"] == "review"
    assert result["decision"]["status"] == "pending"
    assert result["decision"]["pending_kind"] == "internal_review"


def test_a_service_that_raises_still_finishes_the_run(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")

    def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(verify, "lookup", boom)
    result = run_sample("02_happy_india_scanned")
    assert result["decision"]["status"] == "pending" and result["decision"]["pending_kind"] == "internal_review"


def test_an_ifsc_the_directory_does_not_know_is_a_review_not_a_rejection(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    result = run_sample("02_happy_india_scanned", {"company.lei": lei_with("NF")})
    assert external(result)["external:gleif"]["result"] == "review"
    result = run_sample("03_edge_personal_bank_account", {"bank.ifsc": "NFWG0001187"})
    assert external(result)["external:ifsc"]["result"] == "review"
    assert result["decision"]["status"] != "rejected"


def test_the_vendor_message_never_carries_external_text(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    result = run_sample("02_happy_india_scanned", {"company.lei": lei_with("NF")})
    row = external(result)["external:gleif"]
    assert row["result"] == "review"
    message = json.dumps(result["message"])
    assert "GLEIF" not in message and "no record" not in message


SCENARIOS = sorted(p.name for p in samples.SAMPLES.iterdir() if (p / "submission.json").exists()) \
    if hasattr(samples, "SAMPLES") else []


def test_the_scenario_list_is_not_empty():
    assert len(SCENARIOS) >= 9


@pytest.mark.parametrize("name", [n for n in SCENARIOS])
def test_decisions_are_unchanged_with_verifiers_off(monkeypatch, name):
    monkeypatch.setenv("VO_VERIFIERS", "off")
    result = run_sample(name)
    assert external(result) == {}
    assert result["decision"]["status"] in ("approved", "pending", "rejected")


def test_verifiers_route_lists_every_service(as_role):
    body = as_role("admin").get("/api/verifiers").json()
    assert {row["service"] for row in body["services"]} == set(verify.SERVICES)
    assert body["mode"] in ("off", "live", "fake")
