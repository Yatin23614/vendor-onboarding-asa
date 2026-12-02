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
    iban = "DE" + ids.iban_check_digits("DE", "370400440532013000") + "370400440532013000"
    routing = "01100001"
    routing += ids.routing_check_digit(routing)
    de_vat = "12345678"
    de_vat = "DE" + de_vat + str(ids.de_vat_check_digit(de_vat))
    lei = "5493001KJTIIGC8Y1R"
    lei += f"{98 - int(''.join(str(ids.ALPHABET.index(c)) for c in lei + '00')) % 97:02d}"
    # Devanagari digits: Python's \d and isdigit() accept them, JavaScript's \d does not; both must refuse (M4).
    bad = ["", "BADTAX", "123", "abc", "xx", "  ", "0", "GB", "DE", "27aapcb1234f1z5", "१२३४५६७८९", "१२३४५६"]
    return {
        "gstin": [gstin, gstin.lower(), gstin[:-1] + ("A" if gstin[-1] != "A" else "B"), "99AAPCB1234F1Z5",
                  "40AAPCB1234F1Z5", "27AAAQB1234F1Z5", f"{gstin[:2]} {gstin[2:]}", *bad],
        "pan": ["AAPCB1234F", "aapcb1234f", "AAPXB1234F", "AAPC1234F", *bad],
        "ein": ["12-3456789", "07-3456789", "123456789", "12345678", *bad],
        "gb_vat": ["GB 123 4567 89", "GB123456789", "GB999999973", "GB12345678", "123456789", *bad],
        "de_vat": [de_vat, "DE123456789", "DE023456789", "DE12345678", *bad],
        "iban": [iban, iban.lower(), iban[:-1] + "1", "DE8937040044053201300", "GB82WEST12345698765432",
                 "XX12ABCDEFGH", *bad],
        "ifsc": ["SFHB0001234", "sfhb0001234", "SFHB1001234", "SFHB000123", *bad],
        "routing_number": [routing, "011000015", "12345678", *bad],
        "sort_code": ["20-00-00", "200000", "20000", *bad],
        "account_number": ["123456789", "1234", "12345678", "1234567890123456789", "12345a789", *bad],
        "registration_number": ["00000006", "SC123456", "sc123456", "1234567", " 00000006 ", *bad],
        "lei": [lei, lei[:-1] + "0", "ABC", *bad],
    }


def _python_problem(name, value, country):
    from app import ids

    fn = {"gstin": ids.validate_gstin, "pan": ids.validate_pan, "ein": ids.validate_ein,
          "gb_vat": ids.validate_gb_vat, "de_vat": ids.validate_de_vat, "iban": ids.validate_iban,
          "ifsc": ids.validate_ifsc, "routing_number": ids.validate_routing, "sort_code": ids.validate_sort_code,
          "registration_number": ids.validate_uk_company_number, "lei": ids.validate_lei}.get(name)
    if name == "account_number":
        return ids.validate_account_number(value, country)[1]
    return fn(value)[1]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_interface_format_rules_match_the_server():
    cases = _format_cases()
    countries = ["IN", "US", "GB"]
    script = (f"import('{(SRC / 'formats.js').as_uri()}').then(({{VALIDATORS, detectTaxCountry}}) => {{"
              f"const cases = {json.dumps(cases)}; const out = {{}};"
              f"for (const [k, vs] of Object.entries(cases)) out[k] = vs.map((v) => k === 'account_number'"
              f" ? {json.dumps(countries)}.map((c) => VALIDATORS[k](v, c)) : VALIDATORS[k](v));"
              f"out.detect = Object.values(cases).flat().map(detectTaxCountry);"
              f"console.log(JSON.stringify(out)) }})")
    out = json.loads(subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True,
                                    timeout=30, check=True).stdout)
    from app import ids

    for name, values in cases.items():
        if name == "account_number":
            expected = [[_python_problem(name, v, c) for c in countries] for v in values]
        else:
            expected = [_python_problem(name, v, None) for v in values]
        assert out[name] == expected, name
        assert any(p is None for p in (expected if name != "account_number" else [e[0] for e in expected])), name
    assert out["detect"] == [ids.detect_tax_country(v) for vs in cases.values() for v in vs]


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
              "AAPCB1234F", "SFHB0001234", "123456789", "12-3456789"] + _format_cases()["gstin"][:3]
    rows = []
    for key, (group, field, check_id) in fields.items():
        for value in values:
            sub = copy.deepcopy(BASE)
            sub.setdefault(group, {})[field] = value
            got = [c for c in checks.check_formats(ctx(sub)) if c["id"] == check_id and c["result"] == "failed"]
            rows.append([key, value, bool(got)])
    country = BASE["company"]["country"]
    script = (f"import('{(SRC / 'formats.js').as_uri()}').then(({{formatProblem}}) => "
              f"console.log(JSON.stringify({json.dumps(rows)}.map(([k, v]) => !!formatProblem(k, v, '{country}')))))")
    out = json.loads(subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True,
                                    timeout=30, check=True).stdout)
    assert out == [r[2] for r in rows], [r for r, o in zip(rows, out) if o != r[2]]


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
