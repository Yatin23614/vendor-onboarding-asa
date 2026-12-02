"""Format and checksum rules for Indian tax IDs (GSTIN, PAN) and bank identifiers (IFSC, account number).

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


def validate_ifsc(raw: str | None) -> tuple[str, str | None]:
    value = _clean(raw)
    return value, None if IFSC_PATTERN.match(value) else "pattern"


LEI_PATTERN = re.compile(r"^[A-Z0-9]{20}$")


def validate_lei(raw: str | None) -> tuple[str, str | None]:
    """A Legal Entity Identifier: 20 letters and digits; the last two are ISO 17442 check digits (mod 97)."""
    value = _clean(raw)
    if not LEI_PATTERN.match(value):
        return value, "pattern"
    if int("".join(str(ALPHABET.index(c)) for c in value)) % 97 != 1:
        return value, "checksum"
    return value, None


ACCOUNT_DIGITS = (9, 18)  # Indian bank account numbers: digits only, 9 to 18 of them


def validate_account_number(raw: str | None) -> tuple[str, str | None]:
    value = _clean(raw)
    low, high = ACCOUNT_DIGITS
    if not re.fullmatch(r"[0-9]+", value) or not low <= len(value) <= high:  # ASCII only, like formats.js
        return value, "pattern"
    return value, None


# Exact account-number lengths for some banks, keyed on the first four letters of the IFSC: {prefix: {lengths}}.
# A different length is a REVIEW row (checks._check_account_length), never a request to the vendor, so a wrong
# entry can't lock a real vendor out; still, an entry goes in only with a public source from the bank itself, or
# from RBI or NPCI, that states the length for ALL of that bank's accounts (merged banks keep older lengths under
# the new prefix, and a savings-only statement does not cover current accounts). Each entry names its source URL.
#
# Empty on purpose (2026-12-02): the banks' own sites could not be fetched from the build environment, and the
# statements found through search covered only some accounts (for example "the last 11 digits of your 14-digit
# account number" on HDFC Bank's page about personalised savings account numbers, while older HDFC accounts
# have 13 digits). Not added: SBIN, HDFC, ICIC, UTIB, PUNB, KKBK, BARB, CNRB, IDIB, INDB, YESB, UBIN.
BANK_ACCOUNT_LENGTHS: dict[str, frozenset[int]] = {}


def expected_account_lengths(ifsc: str | None) -> frozenset[int] | None:
    """The lengths the bank of this IFSC uses, when the table knows the bank; else None."""
    value, problem = validate_ifsc(ifsc)
    if problem:
        return None
    return BANK_ACCOUNT_LENGTHS.get(value[:4])


TAX_LABEL = "GSTIN"
TAX_EXAMPLE = "27AAPCB1234F1Z5 (15 characters)"

# Other Indian numbers that are sometimes typed where the GSTIN goes. The CIN is the company's registration
# number (21 characters); the Udyam number is the MSME registration (UDYAM-XX-00-0000000).
CIN_PATTERN = re.compile(r"^[LU][0-9]{5}[A-Z]{2}[0-9]{4}[A-Z]{3}[0-9]{6}$")
UDYAM_PATTERN = re.compile(r"^UDYAM[A-Z]{2}[0-9]{2}[0-9]{7}$")
OTHER_ID_NAMES = {"pan": "PAN", "cin": "company registration number (CIN)", "udyam": "Udyam registration number"}


def detect_other_id(raw: str | None) -> str | None:
    """Which other Indian number this value is, when it is not a GSTIN: "pan", "cin", "udyam" or None."""
    value = _clean(raw)
    if validate_pan(value)[1] is None:
        return "pan"
    if CIN_PATTERN.match(value):
        return "cin"
    if UDYAM_PATTERN.match(value):
        return "udyam"
    return None
