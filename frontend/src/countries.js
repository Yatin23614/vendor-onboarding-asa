// The countries a vendor can be registered in, and what each one asks for (ADR-0011). The table itself is
// frontend/src/countries.json, written from backend/app/countries.py by `python -m scripts.export_countries`
// (tests/test_countries.py fails while the two differ). The server decides; this only shapes the form.
import TABLE from './countries.json' with { type: 'json' }

export const COUNTRIES = TABLE
export const COUNTRY_CODES = Object.keys(TABLE)
export const COUNTRY_OPTIONS = COUNTRY_CODES.map((code) => [code, TABLE[code].name])
export const countryName = (code) => TABLE[code]?.name || ''
export const countryInText = (code) => TABLE[code]?.name_in_text || ''

const fieldsOf = (code, group) => TABLE[code]?.[group] || []

// The country's own fields of one group ('company', 'tax' or 'bank'), each {key, label, hint, required, ...}.
export const companyFields = (code) => fieldsOf(code, 'company')
export const taxFields = (code) => fieldsOf(code, 'tax')
export const bankFields = (code) => fieldsOf(code, 'bank')

// Every key that differs by country: cleared when the vendor changes the country.
export const COUNTRY_KEYS = [...new Set(COUNTRY_CODES.flatMap((code) =>
  ['company', 'tax', 'bank'].flatMap((group) => fieldsOf(code, group).map((f) => f.key))))]

export const taxLabel = (code) => taxFields(code).find((f) => f.key === 'tax_id')?.label || 'Tax ID'

// The label of a country field, or null when the country doesn't use it.
export function countryLabel(code, key) {
  for (const group of ['company', 'tax', 'bank']) {
    const field = fieldsOf(code, group).find((f) => f.key === key)
    if (field) return field.label
  }
  return null
}

// The country's fields of a group that must be filled, given the other values (a UK account number and sort code
// are not needed when an IBAN is given). Mirrors countries.required_paths.
export function requiredCountryKeys(code, group, form = {}) {
  const filled = (key) => (form[key] ?? '').toString().trim() !== ''
  return fieldsOf(code, group).filter((f) => f.required && !(f.required_unless && filled(f.required_unless))).map((f) => f.key)
}

// The document slots of a country: [{key, label, hint, when, entities}]. Every country has the same four kinds.
export const documentsOf = (code) => TABLE[code]?.documents || []
export const DOC_KEYS = ['tax_certificate', 'incorporation_certificate', 'bank_letter', 'insurance_certificate']
// The country's name for a document kind; the generic name (schema.DOC_LABELS) for a run with no country.
export const GENERIC_DOC_LABELS = {
  tax_certificate: 'Tax registration certificate',
  incorporation_certificate: 'Certificate of incorporation',
  bank_letter: 'Bank letter or cancelled cheque',
  insurance_certificate: 'Liability insurance certificate',
}
export const docLabel = (code, doc) => documentsOf(code).find((d) => d.key === doc)?.label || GENERIC_DOC_LABELS[doc] || doc
export const docHint = (code, doc) => documentsOf(code).find((d) => d.key === doc)?.hint || ''
export const docLabels = (code) => Object.fromEntries(DOC_KEYS.map((doc) => [doc, docLabel(code, doc)]))
