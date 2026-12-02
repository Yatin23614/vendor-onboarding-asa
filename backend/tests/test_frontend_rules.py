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
         "()1234567", "1-2-3-4-5-6"]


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
