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


@pytest.mark.parametrize("value,problem", [
    ("GB284917518", None), ("GB 284 9175 18", None), ("GB284917519", "checksum"), ("284917518", "prefix"),
    ("GB28491751", "pattern"),
])
def test_gb_vat(value, problem):
    assert ids.validate_gb_vat(value)[1] == problem


@pytest.mark.parametrize("value,problem", [
    ("DE814620937", None), ("DE814620938", "checksum"), ("DE014620937", "pattern"), ("GB814620937", "prefix"),
])
def test_de_vat(value, problem):
    assert ids.validate_de_vat(value)[1] == problem


def test_ein():
    assert ids.validate_ein("842715093") == ("84-2715093", None)
    assert ids.validate_ein("07-1234567")[1] == "prefix"
    assert ids.validate_ein("12-34567")[1] == "pattern"


@pytest.mark.parametrize("value,problem", [
    ("DE89 3704 0044 0532 0130 00", None),
    ("DE88 3704 0044 0532 0130 00", "checksum"),
    ("DE89 3704 0044 0532 0130 0", "length"),
    ("GB29 NWBK 6016 1331 9268 19", None),
    ("1234", "pattern"),
])
def test_iban(value, problem):
    assert ids.validate_iban(value)[1] == problem


def test_routing_checksum():
    assert ids.validate_routing("071999124")[1] is None
    assert ids.validate_routing("071999125")[1] == "checksum"
    assert ids.routing_check_digit("07199912") == "4"


def test_uk_bank_codes_and_account_lengths_per_country():
    assert ids.validate_sort_code("994784") == ("99-47-84", None)
    assert ids.validate_account_number("71625093", "GB")[1] is None
    assert ids.validate_account_number("7162509", "GB")[1] == "pattern"
    assert ids.validate_account_number("4471", "US")[1] is None
    assert ids.validate_account_number("4471", "IN")[1] == "pattern"
    assert ids.validate_account_number("4471")[1] == "pattern"  # India is the default


def test_uk_company_number():
    assert ids.validate_uk_company_number("10942271")[1] is None
    assert ids.validate_uk_company_number("SC123456")[1] is None
    assert ids.validate_uk_company_number("1094227")[1] == "pattern"


def test_detect_tax_country():
    assert ids.detect_tax_country("GB331840675") == "GB"
    assert ids.detect_tax_country("DE814620937") == "DE"
    assert ids.detect_tax_country("27AAPCB4821K1ZC") == "IN"
    assert ids.detect_tax_country("84-2715093") == "US"
    assert ids.detect_tax_country("nonsense") is None


@pytest.mark.parametrize("tax_id,country,valid", [
    ("27AAPCB4821K1ZC", "IN", True), ("84-2715093", "US", True), ("GB284917518", "GB", True),
    ("DE814620937", "DE", True), ("GB284917518", "DE", False), ("84-2715093", None, False),
    ("27AAPCB4821K1ZC", "FR", False),
])
def test_tax_id_valid_follows_the_country(tax_id, country, valid):
    assert ids.tax_id_valid(tax_id, country) is valid
