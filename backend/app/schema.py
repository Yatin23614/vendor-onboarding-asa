"""What a vendor submission looks like.

Almost every field is optional on purpose: real vendors send incomplete forms, and the process
should answer "here is what's missing", not fail with a validation error.
"""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

# The four countries we onboard (ADR-0011, app/countries.py). An empty country is India, as in the India-only
# release (ADR-0009), so its clients and stored drafts still read the same. Rows stored with no country at all
# are read as stored (never through these models), so they still open.
Country = Literal["IN", "US", "GB", "DE"]
EntityType = Literal["company", "llp", "partnership", "sole_proprietor"]
Category = Literal["software", "professional_services", "goods", "logistics", "facilities"]
DocType = Literal["tax_certificate", "incorporation_certificate", "bank_letter", "insurance_certificate"]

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
    country: Country | None = None  # the registered address is in the country of registration (review M9)

    @field_validator("country", mode="before")
    @classmethod
    def _empty(cls, value):
        return None if value == "" else value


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
    def _default(cls, value):
        return "IN" if value is None or value == "" else value  # empty means India (ADR-0011)

    @model_validator(mode="after")
    def _address_in_country(self):
        if self.address.country is None:
            self.address.country = self.country
        elif self.address.country != self.country:
            raise ValueError(f"The registered address must be in the country of registration "
                             f"({COUNTRY_NAMES[self.country]}).")
        return self


class Tax(BaseModel):
    tax_id: str | None = None
    pan: str | None = None  # India only: the PAN is also embedded inside the GSTIN


class Bank(BaseModel):
    """A bank account. Which fields a country uses is in app/countries.py: India the account number and IFSC,
    the US the account and ABA routing numbers, the UK the account number and sort code (or an IBAN), Germany
    the IBAN and BIC."""
    account_holder: str | None = None
    bank_name: str | None = None
    account_number: str | None = None
    ifsc: str | None = None
    routing_number: str | None = None
    sort_code: str | None = None
    iban: str | None = None
    swift: str | None = None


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

    @model_validator(mode="after")
    def _fields_of_the_country(self):
        """A tax or bank field of another country's form is refused (ADR-0011): a German company can't send an
        IFSC code, an Indian one can't send an IBAN. The vendor reads the message, so it names only the field."""
        from app import countries

        problems = countries.foreign_fields(self.company.country, self.model_dump(include={"tax", "bank"}))
        if problems:
            raise ValueError(" ".join(dict.fromkeys(problems)))
        return self
