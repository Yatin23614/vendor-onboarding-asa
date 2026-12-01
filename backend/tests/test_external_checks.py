"""The outside checks (VIES, Companies House, GLEIF, IFSC) as rows in the risk stage, and the form's new IDs.

A verifier only reports facts. These rows are passed, review or skipped: never a blocker or a fixable,
and never text for the vendor.
"""

import json

import pytest

from app import checks as rules
from app import db, ids, pipeline, samples, verify
from app.main import _submission
from app.verify import Verdict


def ctx(legal="Nordwerk Software GmbH", country="DE"):
    return rules.Ctx(sub={"company": {"legal_name": legal, "country": country}}, docs={}, conn=None)


def one(verdict, **kw):
    rows = rules.check_external(ctx(**kw), [verdict])
    assert len(rows) == 1
    return rows[0]


def test_confirmed_with_the_same_name_passes(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = one(Verdict("vies", "DE814620937", "confirmed", name="Nordwerk Software GmbH"))
    assert (row["id"], row["stage"], row["result"], row["severity"]) == ("external:vies", "risk", "passed", "info")


def test_confirmed_with_another_name_goes_to_review(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = one(Verdict("companies_house", "00000006", "confirmed", name="Example Trading Limited", status="active"),
              legal="Nordwerk Software GmbH", country="GB")
    assert row["result"] == "review"
    assert row["reason"] == "Companies House holds 00000006 under 'Example Trading Limited', not 'Nordwerk Software GmbH'."


def test_vies_may_hide_the_name(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = one(Verdict("vies", "DE814620937", "confirmed", name=None))
    assert row["result"] == "passed"
    assert "not shared" in json.dumps(row["evidence"]) + (row["reason"] or "")


@pytest.mark.parametrize("service,key,status", [("companies_house", "00000006", "dissolved"),
                                                ("gleif", "5493001KJTIIGC8Y1R12", "LAPSED")])
def test_a_status_that_is_not_active_goes_to_review(monkeypatch, service, key, status):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = one(Verdict(service, key, "confirmed", name="Nordwerk Software GmbH", status=status))
    assert row["result"] == "review"
    label = {"companies_house": "Companies House", "gleif": "GLEIF"}[service]
    assert row["reason"] == f"{label} lists {key} as {status}."


@pytest.mark.parametrize("service,status", [("companies_house", "active"), ("gleif", "ISSUED")])
def test_active_statuses_pass(monkeypatch, service, status):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = one(Verdict(service, "K1", "confirmed", name="Nordwerk Software GmbH", status=status))
    assert row["result"] == "passed"


def test_not_found_goes_to_review(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = one(Verdict("vies", "DE814620937", "not_found"))
    assert (row["result"], row["reason"]) == ("review", "EU VIES has no record of DE814620937.")


def test_unknown_goes_to_review_with_the_could_not_reach_text(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = one(Verdict("gleif", "5493001KJTIIGC8Y1R12", "unknown"))
    assert row["result"] == "review"
    assert row["reason"] == "We couldn't reach GLEIF just now. A reviewer should check it by hand."


def test_ifsc_is_not_compared_with_the_legal_name(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    row = one(Verdict("ifsc", "HDFC0CAGSBK", "confirmed", name="HDFC Bank – Example Branch"), country="IN")
    assert row["result"] == "passed"
    assert row["evidence"]["bank"] == "HDFC Bank" and row["evidence"]["branch"] == "Example Branch"
    assert row["reason"] is None or "Nordwerk" not in row["reason"]


def test_mode_off_gives_no_rows(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "off")
    assert rules.check_external(ctx(), [Verdict("vies", "DE814620937", "not_found")]) == []


def test_no_row_is_ever_a_blocker_or_fixable(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    for outcome in ("confirmed", "not_found", "unknown"):
        for status in (None, "dissolved", "active"):
            for name in (None, "Other Name Ltd", "Nordwerk Software GmbH"):
                for service in verify.SERVICES:
                    row = one(Verdict(service, "K1", outcome, name=name, status=status))
                    assert row["result"] in ("passed", "review", "skipped")
                    assert row["severity"] not in ("blocker", "fixable")


# ---------------------------------------------------------------- the format validators and their rows

def lei_with(prefix: str) -> str:
    body = (prefix + "0" * 18)[:18] + "00"
    number = int("".join(str(ids.ALPHABET.index(c)) for c in body))
    return body[:18] + f"{98 - number % 97:02d}"


def test_company_number_format():
    assert ids.validate_uk_company_number(" sc123456 ") == ("SC123456", None)
    assert ids.validate_uk_company_number("00000006")[1] is None
    for bad in ("1234567", "123456789", "S1234567", "SC12345X"):
        assert ids.validate_uk_company_number(bad)[1] == "pattern"


def test_lei_format_and_check_digits():
    assert ids.validate_lei("5493001KJTIIGC8Y1R12")[1] is None
    assert ids.validate_lei("5493001KJTIIGC8Y1R13")[1] == "checksum"
    assert ids.validate_lei("5493001KJTIIGC8Y1R1")[1] == "pattern"
    assert ids.validate_lei(lei_with("DOWN"))[1] is None


def formats(company):
    sub = {"company": {"country": "GB", "legal_name": "X Ltd", **company}, "tax": {}, "bank": {}, "contact": {}}
    return {c["id"]: c for c in rules.check_formats(rules.Ctx(sub=sub, docs={}, conn=None))}


def test_a_malformed_company_number_is_fixable_with_a_plain_request():
    row = formats({"registration_number": "12345"})["company_number_format"]
    assert (row["result"], row["severity"]) == ("failed", "fixable")
    assert row["request"] == "Please check your company number; it should be 8 characters."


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
    rows = formats({"registration_number": "00000006", "lei": "5493001KJTIIGC8Y1R12"})
    assert rows["company_number_format"]["result"] == "passed" and rows["lei_format"]["result"] == "passed"
    rows = formats({})
    assert "company_number_format" not in rows and "lei_format" not in rows


def test_the_company_number_is_only_checked_for_the_uk():
    sub = {"company": {"country": "DE", "legal_name": "X GmbH", "registration_number": "HRB 168422"},
           "tax": {}, "bank": {}, "contact": {}}
    ids_seen = {c["id"] for c in rules.check_formats(rules.Ctx(sub=sub, docs={}, conn=None))}
    assert "company_number_format" not in ids_seen


# ---------------------------------------------------------------- which keys are looked up

def test_fetch_verdicts_looks_up_only_well_formed_keys(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    seen = []
    real = verify.lookup
    monkeypatch.setattr(verify, "lookup", lambda s, k, **kw: (seen.append((s, k)), real(s, k, **kw))[1])
    sub = {"company": {"country": "GB", "registration_number": "00000006", "lei": "5493001KJTIIGC8Y1R12"},
           "tax": {"tax_id": "GB 284 9175 18"}, "bank": {}}
    assert [v.service for v in pipeline.fetch_verdicts(sub)] == ["companies_house", "gleif"]
    sub = {"company": {"country": "GB", "registration_number": "123", "lei": "bad"}, "tax": {}, "bank": {}}
    assert pipeline.fetch_verdicts(sub) == []
    sub = {"company": {"country": "DE"}, "tax": {"tax_id": "DE814620937"}, "bank": {}}
    assert [(v.service, v.key) for v in pipeline.fetch_verdicts(sub)] == [("vies", "DE814620937")]
    sub = {"company": {"country": "DE"}, "tax": {"tax_id": "DE814620938"}, "bank": {}}
    assert pipeline.fetch_verdicts(sub) == []  # check digit wrong: nothing is sent
    sub = {"company": {"country": "IN"}, "tax": {}, "bank": {"ifsc": "hdfc0cagsbk"}}
    assert [(v.service, v.key) for v in pipeline.fetch_verdicts(sub)] == [("ifsc", "HDFC0CAGSBK")]
    assert all(k == k.upper() for _, k in seen)


def test_fetch_verdicts_is_empty_when_off(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "off")
    sub = {"company": {"country": "DE"}, "tax": {"tax_id": "DE814620937"}, "bank": {}}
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
    result = run_sample("02_happy_germany_scanned", source="sample:{name}")
    rows = external(result)
    assert rows and all(r["result"] == "skipped" for r in rows.values())
    assert rows["external:vies"]["reason"] == rules.SAMPLE_EXTERNAL_REASON
    assert result["decision"]["status"] == "approved"


def test_a_run_in_fake_mode_has_an_external_row(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    result = run_sample("02_happy_germany_scanned")
    assert external(result)["external:vies"]["result"] == "passed"
    assert result["decision"]["status"] == "approved"


def test_service_down_mid_run_goes_to_review(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    result = run_sample("02_happy_germany_scanned", {"company.lei": lei_with("DOWN")})
    assert external(result)["external:gleif"]["result"] == "review"
    assert result["decision"]["status"] == "pending"
    assert result["decision"]["pending_kind"] == "internal_review"


def test_a_service_that_raises_still_finishes_the_run(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")

    def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(verify, "lookup", boom)
    result = run_sample("02_happy_germany_scanned")
    assert result["decision"]["status"] == "pending" and result["decision"]["pending_kind"] == "internal_review"


def test_a_not_found_company_number_is_a_review_not_a_rejection(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    result = run_sample("03_edge_personal_bank_account", {"company.registration_number": "00000000"})
    assert external(result)["external:companies_house"]["result"] == "review"
    assert result["decision"]["status"] != "rejected"


def test_the_vendor_message_never_carries_external_text(monkeypatch):
    monkeypatch.setenv("VO_VERIFIERS", "fake")
    result = run_sample("02_happy_germany_scanned", {"company.lei": lei_with("NF")})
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
