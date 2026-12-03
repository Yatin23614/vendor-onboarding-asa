"""The interface repeats a few server rules so its hints and buttons match what the server accepts. These tests
keep the two in step (H1 review I2, M5); the server still decides."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.checks import phone_ok

SRC = Path(__file__).resolve().parents[2] / "frontend" / "src"
CASES = ["+91 98200 11223", "(020) 7946 0958", "+44 (0)20 7946 0958", "+1-312-555-0148", "202.555.0143", "1234567",
         "123456789012345", " +91 98200 11223 ", "", "n/a", "123456", "1234567890123456", "((((((123456", "+(12)-3",
         "0000000", "98765 4321 ext 2", "98 + 7654321", "+91  98200 11223", "(12)(34) 567890", "++91 98200 11223",
         "()1234567", "1-2-3-4-5-6", "९८२०० ११२२३", "+91 ९८२०० ११२२३", "٩٨٢٠٠١١٢٢٣"]  # non-ASCII digits: refused (M4)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_interface_phone_rule_matches_the_server():
    script = (f"import('{(SRC / 'phone.js').as_uri()}').then(({{phoneOk}}) => "
              f"console.log(JSON.stringify({json.dumps(CASES)}.map(phoneOk))))")
    out = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30,
                         check=True).stdout
    assert json.loads(out) == [phone_ok(c) for c in CASES]


def test_both_correction_forms_have_a_phone_field():
    assert "['contact', 'phone', 'Contact phone', 'tel']" in (SRC / "pages" / "portal" / "patch.js").read_text()
    verdict = (SRC / "pages" / "run" / "Verdict.jsx").read_text()
    assert 'name="phone"' in verdict and "patch.contact = { phone: v('phone') }" in verdict


# ---------------------------------------------------------------- format hints (walkthrough 2)

def _format_cases():
    from app import ids

    gstin = "27AAPCB1234F1Z"
    gstin += ids.gstin_check_char(gstin)
    lei = "5493001KJTIIGC8Y1R"
    lei += f"{98 - int(''.join(str(ids.ALPHABET.index(c)) for c in lei + '00')) % 97:02d}"
    # Devanagari digits: Python's \d and isdigit() accept them, JavaScript's \d does not; both must refuse (M4).
    bad = ["", "BADTAX", "123", "abc", "xx", "  ", "0", "GB", "DE", "27aapcb1234f1z5", "१२३४५६७८९", "१२३४५६"]
    return {
        "gstin": [gstin, gstin.lower(), gstin[:-1] + ("A" if gstin[-1] != "A" else "B"), "99AAPCB1234F1Z5",
                  "40AAPCB1234F1Z5", "27AAAQB1234F1Z5", f"{gstin[:2]} {gstin[2:]}", *bad],
        "pan": ["AAPCB1234F", "aapcb1234f", "AAPXB1234F", "AAPC1234F", *bad],
        "ifsc": ["SFHB0001234", "sfhb0001234", "SFHB1001234", "SFHB000123", *bad],
        "account_number": ["123456789", "1234", "12345678", "123456789012345678", "1234567890123456789",
                           "12345a789", "5020 0041 8733", *bad],
        "lei": [lei, lei[:-1] + "0", "ABC", *bad],
        **_foreign_cases(bad),
    }


def _foreign_cases(bad):
    """The US, UK and German rules (ADR-0011): `name:country` runs the rule for that country."""
    from app import ids

    gb = "GB1234567" + f"{(-sum(int(d) * w for d, w in zip('1234567', range(8, 1, -1)))) % 97:02d}"
    de = "DE13579246" + str(ids.de_vat_check_digit("13579246"))
    de_iban = f"DE{ids.iban_check_digits('DE', '370400440532013000')}370400440532013000"
    gb_iban = f"GB{ids.iban_check_digits('GB', 'NWBK60161331926819')}NWBK60161331926819"
    routing = "07100001" + ids.routing_check_digit("07100001")
    return {
        "ein": ["12-3456789", "123456789", "00-3456789", "1234567", "12-345678a", *bad],
        "gb_vat": [gb, gb.lower(), f"GB {gb[2:5]} {gb[5:9]} {gb[9:]}", gb[:-1] + ("0" if gb[-1] != "0" else "1"),
                   "GB12345", "DE123456789", *bad],
        "de_vat": [de, de.lower(), de[:-1] + str((int(de[-1]) + 1) % 10), "DE012345678", "DE12345678", "GB123456789", *bad],
        "iban": [de_iban, gb_iban, " ".join(de_iban[i:i + 4] for i in range(0, 22, 4)), de_iban[:-1] + "9",
                 de_iban[:-2], "XX00ABCDEFGH", *bad],
        "routing_number": [routing, routing[:-1] + str((int(routing[-1]) + 1) % 10), "12345678", *bad],
        "sort_code": ["20-00-00", "200000", "20 00 00", "2000000", "20-00-0a", *bad],
        "uk_company_number": ["00000006", "SC123456", "sc123456", "1234567", "SC12345A", *bad],
        "account_number:US": ["1234", "123", "12345678901234567", "123456789012345678", *bad],
        "account_number:GB": ["12345678", "1234567", "123456789", *bad],
    }


OTHER_IDS = ["AAPCB1234F", "aapcb 1234f", "U63030MH2019PTC324519", "UDYAM-MH-27-0012345", "UDYAM-MH-27-001234",
             "GB284917518", "DE814620937", "12-3456789", "27AAPCB4821K1ZC", ""]


def _python_problem(name, value):
    from app import countries, ids

    rules = {**countries.VALIDATORS, "account_number": countries.VALIDATORS["account_number:IN"], "lei": ids.validate_lei}
    return rules[name](value)[1]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_interface_format_rules_match_the_server():
    cases = _format_cases()
    script = (f"import('{(SRC / 'formats.js').as_uri()}').then(({{VALIDATORS, detectOtherId}}) => {{"
              f"const cases = {json.dumps(cases)}; const out = {{}};"
              f"for (const [k, vs] of Object.entries(cases)) {{ const [n, c] = k.split(':');"
              f" out[k] = vs.map((v) => (c ? VALIDATORS[n](v, c) : VALIDATORS[n](v))) }}"
              f"out.other = {json.dumps(OTHER_IDS)}.map(detectOtherId);"
              f"out.names = Object.keys(VALIDATORS).sort();"
              f"console.log(JSON.stringify(out)) }})")
    out = json.loads(subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True,
                                    timeout=30, check=True).stdout)
    from app import ids

    for name, values in cases.items():
        expected = [_python_problem(name, v) for v in values]
        assert out[name] == expected, name
        assert any(p is None for p in expected), name
    assert out["other"] == [ids.detect_other_id(v) for v in OTHER_IDS]
    assert out["names"] == sorted({name.split(":")[0] for name in cases})
    # every rule the country table names has a twin in formats.js
    from app import countries

    named = {f.validator.split(":")[0] for c in countries.COUNTRIES.values() for f in c.company + c.tax + c.bank if f.validator}
    assert named <= set(out["names"])


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_interface_flags_exactly_what_the_server_asks_to_fix():
    """formatProblem gives a hint exactly when checks.check_formats makes a fixable row for that field."""
    from app import checks
    from tests.test_rules import BASE, ctx
    import copy

    fields = {"tax_id": ("tax", "tax_id", "tax_id_format"), "pan": ("tax", "pan", "pan_format"),
              "ifsc": ("bank", "ifsc", "bank_format:ifsc"), "account_number": ("bank", "account_number", "bank_format:account_number"),
              "email": ("contact", "email", "email"), "phone": ("contact", "phone", "phone")}
    values = ["BADTAX", "123", "abc", "xx", "not-an-email", "abc-phone", "a@b.example", "+91 98200 11223",
              "AAPCB1234F", "SFHB0001234", "123456789", "12-3456789", "U63030MH2019PTC324519",
              "12345678", "1234567890123456789"] + _format_cases()["gstin"][:3]
    rows = []
    for key, (group, field, check_id) in fields.items():
        for value in values:
            sub = copy.deepcopy(BASE)
            sub.setdefault(group, {})[field] = value
            got = [c for c in checks.check_formats(ctx(sub)) if c["id"] == check_id and c["result"] == "failed"]
            rows.append([key, value, bool(got)])
    script = (f"import('{(SRC / 'formats.js').as_uri()}').then(({{formatProblem}}) => "
              f"console.log(JSON.stringify({json.dumps(rows)}.map(([k, v]) => !!formatProblem(k, v)))))")
    out = json.loads(subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True,
                                    timeout=30, check=True).stdout)
    assert out == [r[2] for r in rows], [r for r, o in zip(rows, out) if o != r[2]]


FOREIGN_BASE = {  # one valid vendor per country, made-up numbers with right check digits
    "US": {"tax": {"tax_id": "12-3456789"}, "bank": {"account_number": "4471902266", "routing_number": "071000013"}},
    "GB": {"tax": {"tax_id": "GB123456782"}, "bank": {"account_number": "31926819", "sort_code": "60-16-13"}},
    "DE": {"tax": {"tax_id": "DE135792460"}, "bank": {"iban": "DE44500105175407324931"}},
}


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("country", ["US", "GB", "DE"])
def test_the_interface_flags_exactly_what_the_server_asks_to_fix_in_each_country(country):
    """The same promise outside India: formatProblem(key, value, country) hints exactly when check_formats asks."""
    from app import checks, countries
    from tests.test_rules import BASE, ctx
    import copy

    table = countries.get(country)
    fields = {"tax_id": ("tax", "tax_id", "tax_id_format")}
    for f in table.bank:
        if f.validator:
            fields[f.key] = ("bank", f.key, f"bank_format:{f.key}")
    if country == "GB":
        fields["registration_number"] = ("company", "registration_number", "company_number_format")
    cases = _foreign_cases([])
    values = ["BADTAX", "123", "abc", "12345678", "1234567890123456789", "27AAPCB4821K1ZC", "AAPCB1234F",
              "00000006", "SC123456", *cases["ein"][:3], *cases["gb_vat"][:4], *cases["de_vat"][:3], *cases["iban"][:4],
              *cases["routing_number"][:2], *cases["sort_code"][:3]]
    rows = []
    for key, (group, field, check_id) in fields.items():
        for value in values:
            sub = copy.deepcopy(BASE)
            sub["company"]["country"] = country
            sub["company"]["address"]["country"] = country
            sub["tax"] = dict(FOREIGN_BASE[country]["tax"])
            sub["bank"] = {"account_holder": sub["bank"]["account_holder"], **FOREIGN_BASE[country]["bank"]}
            sub.setdefault(group, {})[field] = value
            got = [c for c in checks.check_formats(ctx(sub)) if c["id"] == check_id and c["result"] == "failed"]
            rows.append([key, value, bool(got)])
    script = (f"import('{(SRC / 'formats.js').as_uri()}').then(({{formatProblem}}) => "
              f"console.log(JSON.stringify({json.dumps(rows)}.map(([k, v]) => !!formatProblem(k, v, {json.dumps(country)})))))")
    out = json.loads(subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True,
                                    timeout=30, check=True).stdout)
    assert out == [r[2] for r in rows], [r for r, o in zip(rows, out) if o != r[2]]
    assert any(r[2] for r in rows) and not all(r[2] for r in rows)


def test_the_review_form_greys_out_approve_from_the_same_list_the_server_checks():
    """Final review I2: Approve is disabled for everyone in run.cannot_approve (the sender too), and the note
    names both reasons, like pipeline.SELF_APPROVAL."""
    verdict = (SRC / "pages" / "run" / "Verdict.jsx").read_text()
    assert "(run.cannot_approve || []).includes(user?.email)" in verdict
    assert "You sent this submission, or changed its bank or contact details in a correction" in verdict


def test_a_reviewers_reject_is_not_shown_as_a_hard_stop():
    """Final review M1: a manual Reject adds a reviewer_rejected blocker, so only the absence of a review makes
    a rejection a hard stop; otherwise the risk score and review items would be hidden as "decided"."""
    verdict = (SRC / "pages" / "run" / "Verdict.jsx").read_text()
    assert "const hardStop = decision.status === 'rejected' && !run.result.review" in verdict


def test_a_doubled_space_in_a_phone_is_tidied_on_save_not_sent_back():
    """Final review M5: "+91  98200 11223" is the same number. It passes on both sides and is stored tidied."""
    from app import pipeline
    from app.schema import tidy_phone

    assert phone_ok("+91  98200 11223") and phone_ok("+91 \t98200   11223 ")
    stored = pipeline.submission({"contact": {"phone": "  +91  98200   11223 "}})
    assert stored.contact.phone == "+91 98200 11223"
    assert tidy_phone("+91\t\t98200 11223") == "+91 98200 11223"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_interface_tidies_a_phone_like_the_server():
    from app.schema import tidy_phone

    values = ["+91  98200 11223", " a\t\tb  ", "", "1 2"]
    script = (f"import('{(SRC / 'phone.js').as_uri()}').then(({{tidyPhone}}) => "
              f"console.log(JSON.stringify({json.dumps(values)}.map(tidyPhone))))")
    out = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30,
                         check=True).stdout
    assert json.loads(out) == [tidy_phone(v) for v in values]


def test_pips_hint_is_announced_once_on_phones_while_the_chat_is_open():
    """Final review M7: with the chat open the hint is the log's first item; the sr-only live region is rendered
    only while the chat is closed (rendered conditionally, not blanked, so closing does not re-announce it)."""
    pet = (SRC / "pet" / "Pet.jsx").read_text()
    assert '!open && <p className="sr-only" aria-live="polite" aria-atomic="true">{say}</p>' in pet
    assert '{narrow && say && <li className="pet-say">{say}</li>}' in pet


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_interface_account_length_table_and_hint_match_the_server(monkeypatch):
    """formats.js has the same BANK_ACCOUNT_LENGTHS as ids.py, and with the same table its hint appears exactly
    when checks makes the account-length review row (a hint, never a block)."""
    from app import checks, ids

    script = (f"import('{(SRC / 'formats.js').as_uri()}').then(({{BANK_ACCOUNT_LENGTHS}}) => "
              "console.log(JSON.stringify(BANK_ACCOUNT_LENGTHS)))")
    table = json.loads(subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True,
                                      timeout=30, check=True).stdout)
    assert {k: sorted(v) for k, v in table.items()} == {k: sorted(v) for k, v in ids.BANK_ACCOUNT_LENGTHS.items()}

    test_table = {"SFHB": [14], "DKHB": [11, 15]}
    monkeypatch.setattr(ids, "BANK_ACCOUNT_LENGTHS", {k: frozenset(v) for k, v in test_table.items()})
    cases = [(i, a) for i in ("SFHB0000456", "sfhb0000456", "DKHB0004271", "ASCB0002214", "SFHB000045", "")
             for a in ("50200099887766", "502000998877", "912020045518273", "12345678901", "12345678", "abc", "")]
    rows = []
    for ifsc, account in cases:
        c = checks.Checks("formats")
        checks._check_bank_formats(c, {"bank": {"ifsc": ifsc, "account_number": account}})
        rows.append(any(r["id"] == "bank_format:account_length" and r["result"] == "review" for r in c.items))
    script = (f"import('{(SRC / 'formats.js').as_uri()}').then(({{accountLengthHint}}) => console.log(JSON.stringify("
              f"{json.dumps(cases)}.map(([i, a]) => !!accountLengthHint(i, a, {json.dumps(test_table)})))))")
    out = json.loads(subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True,
                                    timeout=30, check=True).stdout)
    assert out == rows and any(rows)
