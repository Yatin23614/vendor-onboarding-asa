"""What a vendor submission looks like.

Almost every field is optional on purpose: real vendors send incomplete forms, and the process
should answer "here is what's missing", not fail with a validation error.
"""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

# India only (ADR-0009): the form takes a GSTIN and a PAN. Rows stored before that may name another country; they
# are read as stored (never through these models), so they still open.
Country = Literal["IN"]
EntityType = Literal["company", "llp", "partnership", "sole_proprietor"]
Category = Literal["software", "professional_services", "goods", "logistics", "facilities"]
DocType = Literal["tax_certificate", "incorporation_certificate", "bank_letter", "insurance_certificate"]

# Names for showing a run's country, including the countries of rows stored before ADR-0009.
COUNTRY_NAMES = {"IN": "India", "US": "United States", "GB": "United Kingdom", "DE": "Germany"}
DOC_LABELS = {
    "tax_certificate": "Tax registration certificate",
    "incorporation_certificate": "Certificate of incorporation",
    "bank_letter": "Bank letter or cancelled cheque",
    "insurance_certificate": "Liability insurance certificate",
}


class Address(BaseModel):
    line1: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    country: Country = "IN"  # the registered address is in India too (review M9); old rows open as stored

    @field_validator("country", mode="before")
    @classmethod
    def _india(cls, value):
        return "IN" if value is None or value == "" else value


class Company(BaseModel):
    legal_name: str | None = None
    trade_name: str | None = None
    entity_type: EntityType | None = None
    country: Country = "IN"
    registration_number: str | None = Field(default=None, max_length=64)
    lei: str | None = Field(default=None, max_length=64)  # optional Legal Entity Identifier (20 characters)
    address: Address = Field(default_factory=Address)
    website: str | None = None

    @field_validator("country", mode="before")
    @classmethod
    def _india(cls, value):
        return "IN" if value is None or value == "" else value  # empty means India; any other country is a 422


class Tax(BaseModel):
    tax_id: str | None = None
    pan: str | None = None  # the PAN is also embedded inside the GSTIN


class Bank(BaseModel):
    """An Indian bank account: the account number and the branch's IFSC code."""
    account_holder: str | None = None
    bank_name: str | None = None
    account_number: str | None = None
    ifsc: str | None = None


def tidy_phone(value):
    """A phone number as stored: runs of spaces or tabs become one space, and the ends are trimmed (final review
    M5: "+91  98200 11223" is the same number, not a mistake to send back). phone.js does the same."""
    return re.sub(r"[ \t]+", " ", value).strip() if isinstance(value, str) else value


class Contact(BaseModel):
    name: str | None = None
    email: str | None = None
    phone: str | None = Field(default=None, max_length=40)

    @field_validator("phone", mode="before")
    @classmethod
    def _tidy_phone(cls, value):
        return tidy_phone(value)  # before the length check, so it counts the tidied number


MAX_REVIEW_NOTE = 300


class DocumentReview(BaseModel):
    """The vendor's "please have a person look at this document" (ADR-0008). Strict: `true` only, no strings,
    no extra keys. It adds a review row to the run; it never skips a check."""
    model_config = ConfigDict(strict=True, extra="forbid")
    review_requested: StrictBool = False
    note: str | None = Field(default=None, max_length=MAX_REVIEW_NOTE)

    @field_validator("note", mode="after")
    @classmethod
    def _tidy_note(cls, value):
        value = " ".join(value.split()) if isinstance(value, str) else value
        return value or None


class Submission(BaseModel):
    company: Company = Field(default_factory=Company)
    tax: Tax = Field(default_factory=Tax)
    bank: Bank = Field(default_factory=Bank)
    contact: Contact = Field(default_factory=Contact)
    category: Category | None = None
    annual_spend_usd: float | None = None
    # Documents the vendor asked a person to look at, by declared type (only slots with a file count).
    document_reviews: dict[DocType, DocumentReview] = Field(default_factory=dict)
    # Filled by the server: declared document type -> stored document id.
    documents: dict[str, str] = Field(default_factory=dict)
