import pytest

from app import ids


@pytest.mark.parametrize("value,problem", [
    ("27AAPCB4821K1ZC", None),
    ("27 AAPCB 4821K1ZC", None),
    ("27AAPCB4821K1ZD", "checksum"),
    ("27AAPCB4821K1Z", "length"),
    ("99AAPCB4821K1ZC", "checksum"),
    ("27aapcb4821k1zc", None),
    ("ABAAPCB4821K1ZC", "pattern"),
])
def test_gstin(value, problem):
    assert ids.validate_gstin(value)[1] == problem


def test_pan_holder_type():
    assert ids.validate_pan("AAPCB4821K") == ("AAPCB4821K", None)
    assert ids.validate_pan("AAPZB4821K")[1] == "pan_type"
    assert ids.validate_pan("AAPCB482")[1] == "pattern"


def test_bank_codes():
    assert ids.validate_ifsc("SFHB0000123")[1] is None
    assert ids.validate_ifsc("SFHB1000123")[1] == "pattern"


@pytest.mark.parametrize("value,problem", [
    ("123456789", None), ("123456789012345678", None), ("5020 0041 873365", None),
    ("12345678", "pattern"), ("1234567890123456789", "pattern"), ("12345678A", "pattern"),
    ("१२३४५६७८९", "pattern"),  # Devanagari digits: the form's JavaScript refuses them too
])
def test_account_number_is_9_to_18_ascii_digits(value, problem):
    assert ids.validate_account_number(value)[1] == problem


@pytest.mark.parametrize("value,kind", [
    ("AAPCB4821K", "pan"), ("aapcb 4821k", "pan"), ("U63030MH2019PTC324519", "cin"),
    ("UDYAM-MH-27-0012345", "udyam"), ("nonsense", None), ("GB284917518", None),
])
def test_other_indian_numbers_typed_where_the_gstin_goes_are_named(value, kind):
    assert ids.detect_other_id(value) == kind


def test_only_indian_validators_are_left():
    for gone in ("validate_ein", "validate_gb_vat", "validate_de_vat", "validate_iban", "validate_routing",
                 "validate_sort_code", "validate_uk_company_number", "detect_tax_country", "TAX_VALIDATORS"):
        assert not hasattr(ids, gone), gone
