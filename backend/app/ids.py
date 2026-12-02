"""Format and checksum rules for tax IDs and bank identifiers.

Every validator returns (normalised value, problem code or None). Problem codes are turned into
plain-language reasons in checks.py.
"""

import re

# Digits are always written [0-9], never \d or str.isdigit(): those also accept Devanagari and other digits,
# which the form's JavaScript rejects (final review M4).
ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def tax_key(tax_id: str | None) -> str:
    """A tax ID as stored and looked up: no spaces, dashes, dots or slashes, upper case."""
    return re.sub(r"[\s\-./]", "", tax_id or "").upper()

GSTIN_PATTERN = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
GST_STATE_CODES = {f"{n:02d}" for n in range(1, 39)} | {"97", "99"}
PAN_PATTERN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
# 4th letter of a PAN says what kind of holder it is.
PAN_HOLDER = {"C": "company", "P": "individual", "F": "partnership", "H": "huf", "A": "aop",
              "T": "trust", "B": "boi", "L": "local_authority", "J": "artificial_person", "G": "government"}
IFSC_PATTERN = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")

# EIN prefixes the IRS has never issued.
EIN_BAD_PREFIXES = {"00", "07", "08", "09", "17", "18", "19", "28", "29", "49", "69", "70", "78", "79", "89", "96", "97"}

IBAN_LENGTHS = {"DE": 22, "GB": 22, "FR": 27, "NL": 18, "ES": 24, "IT": 27, "IE": 22, "CH": 21, "AE": 23}

# GST state codes for the states the sample data uses; anything else is not cross-checked.
GST_STATES = {
    "27": "maharashtra", "29": "karnataka", "33": "tamil nadu", "07": "delhi", "24": "gujarat",
    "36": "telangana", "09": "uttar pradesh", "19": "west bengal", "06": "haryana", "32": "kerala",
}


def _clean(raw: str | None) -> str:
    return re.sub(r"[\s\-./]", "", (raw or "")).upper()


def gstin_check_char(first14: str) -> str:
    total = 0
    for i, char in enumerate(first14):
        product = ALPHABET.index(char) * (1 if i % 2 == 0 else 2)
        total += product // 36 + product % 36
    return ALPHABET[(36 - total % 36) % 36]


def validate_gstin(raw: str | None) -> tuple[str, str | None]:
    value = _clean(raw)
    if len(value) != 15:
        return value, "length"
    if not GSTIN_PATTERN.match(value):
        return value, "pattern"
    if value[:2] not in GST_STATE_CODES:
        return value, "state_code"
    if value[5] not in PAN_HOLDER:
        return value, "pan_type"
    if gstin_check_char(value[:14]) != value[14]:
        return value, "checksum"
    return value, None


def validate_pan(raw: str | None) -> tuple[str, str | None]:
    value = _clean(raw)
    if not PAN_PATTERN.match(value):
        return value, "pattern"
    if value[3] not in PAN_HOLDER:
        return value, "pan_type"
    return value, None


def validate_ein(raw: str | None) -> tuple[str, str | None]:
    value = _clean(raw)
    if not re.fullmatch(r"[0-9]{9}", value):
        return value, "pattern"
    if value[:2] in EIN_BAD_PREFIXES:
        return value, "prefix"
    return f"{value[:2]}-{value[2:]}", None


def validate_gb_vat(raw: str | None) -> tuple[str, str | None]:
    value = _clean(raw)
    if not value.startswith("GB"):
        return value, "prefix"
    digits = value[2:]
    if not re.fullmatch(r"[0-9]{9}", digits):
        return value, "pattern"
    total = sum(int(d) * w for d, w in zip(digits[:7], range(8, 1, -1)))
    check = int(digits[7:])
    if (total + check) % 97 != 0 and (total + check + 55) % 97 != 0:
        return value, "checksum"
    return value, None


def validate_de_vat(raw: str | None) -> tuple[str, str | None]:
    value = _clean(raw)
    if not value.startswith("DE"):
        return value, "prefix"
    digits = value[2:]
    if not re.fullmatch(r"[1-9][0-9]{8}", digits):
        return value, "pattern"
    if de_vat_check_digit(digits[:8]) != int(digits[8]):
        return value, "checksum"
    return value, None


def de_vat_check_digit(first8: str) -> int:
    """ISO 7064 MOD 11,10, as used by the German USt-IdNr."""
    product = 10
    for d in first8:
        total = (int(d) + product) % 10 or 10
        product = (2 * total) % 11
    check = 11 - product
    return 0 if check == 10 else check


def validate_iban(raw: str | None) -> tuple[str, str | None]:
    value = _clean(raw)
    if not re.fullmatch(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{8,30}", value):
        return value, "pattern"
    expected = IBAN_LENGTHS.get(value[:2])
    if expected and len(value) != expected:
        return value, "length"
    if iban_mod97(value) != 1:
        return value, "checksum"
    return value, None


def iban_mod97(iban: str) -> int:
    rearranged = iban[4:] + iban[:4]
    return int("".join(str(ALPHABET.index(c)) for c in rearranged)) % 97


def iban_check_digits(country: str, bban: str) -> str:
    return f"{98 - iban_mod97(country + '00' + bban):02d}"


def validate_ifsc(raw: str | None) -> tuple[str, str | None]:
    value = _clean(raw)
    return value, None if IFSC_PATTERN.match(value) else "pattern"


UK_COMPANY_NUMBER_PATTERN = re.compile(r"^([0-9]{8}|[A-Z]{2}[0-9]{6})$")
LEI_PATTERN = re.compile(r"^[A-Z0-9]{20}$")


def validate_uk_company_number(raw: str | None) -> tuple[str, str | None]:
    """A Companies House number: 8 digits, or 2 letters and 6 digits (e.g. SC123456)."""
    value = (raw or "").strip().upper()
    return value, None if UK_COMPANY_NUMBER_PATTERN.match(value) else "pattern"


def validate_lei(raw: str | None) -> tuple[str, str | None]:
    """A Legal Entity Identifier: 20 letters and digits; the last two are ISO 17442 check digits (mod 97)."""
    value = _clean(raw)
    if not LEI_PATTERN.match(value):
        return value, "pattern"
    if int("".join(str(ALPHABET.index(c)) for c in value)) % 97 != 1:
        return value, "checksum"
    return value, None


def validate_routing(raw: str | None) -> tuple[str, str | None]:
    value = _clean(raw)
    if not re.fullmatch(r"[0-9]{9}", value):
        return value, "pattern"
    d = [int(c) for c in value]
    if (3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + (d[2] + d[5] + d[8])) % 10:
        return value, "checksum"
    return value, None


def routing_check_digit(first8: str) -> str:
    d = [int(c) for c in first8]
    partial = 3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + (d[2] + d[5])
    return str((10 - partial % 10) % 10)


def validate_sort_code(raw: str | None) -> tuple[str, str | None]:
    value = _clean(raw)
    if not re.fullmatch(r"[0-9]{6}", value):
        return value, "pattern"
    return f"{value[:2]}-{value[2:4]}-{value[4:]}", None


ACCOUNT_LENGTHS = {"IN": (9, 18), "US": (4, 17), "GB": (8, 8)}


def validate_account_number(raw: str | None, country: str) -> tuple[str, str | None]:
    value = _clean(raw)
    low, high = ACCOUNT_LENGTHS.get(country, (4, 34))
    if not re.fullmatch(r"[0-9]+", value) or not low <= len(value) <= high:  # ASCII only, like formats.js
        return value, "pattern"
    return value, None


TAX_VALIDATORS = {
    "IN": ("GSTIN", validate_gstin),
    "US": ("EIN", validate_ein),
    "GB": ("UK VAT number", validate_gb_vat),
    "DE": ("German VAT ID (USt-IdNr.)", validate_de_vat),
}

TAX_EXAMPLES = {
    "IN": "27AAPCB1234F1Z5 (15 characters)",
    "US": "12-3456789 (9 digits)",
    "GB": "GB 123 4567 89 (GB + 9 digits)",
    "DE": "DE123456789 (DE + 9 digits)",
}


def validate_tax_id(raw: str | None, country: str) -> tuple[str, str | None]:
    _, validator = TAX_VALIDATORS[country]
    return validator(raw)


def detect_tax_country(raw: str | None) -> str | None:
    """Which country's tax ID format this value fully matches, if any."""
    for country, (_, validator) in TAX_VALIDATORS.items():
        if validator(raw)[1] is None:
            return country
    return None
