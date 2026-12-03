// The labels and the submission shape of the vendor form, without React, so steps.js and the node checks
// (scripts/unit_portal.mjs) can use them. VendorFields.jsx re-exports them.
import { bankFields, companyFields, countryLabel, taxFields } from '../countries.js'

// One label per form key (the key is the name of the input). A country's own fields take their label from the
// country table (labelOf).
export const LABELS = {
  country: 'Country of registration',
  legal_name: 'Legal company name', trade_name: 'Trade name (if different)', entity_type: 'Type of business',
  line1: 'Registered address', city: 'City', state: 'State / region',
  postal_code: 'Postal code', tax_id: 'Tax ID', pan: 'PAN', account_holder: 'Account holder name', bank_name: 'Bank name',
  account_number: 'Account number', ifsc: 'IFSC code', routing_number: 'ABA routing number', sort_code: 'Sort code',
  iban: 'IBAN', swift: 'BIC / SWIFT', registration_number: 'Company number (Companies House)',
  contact_name: 'Contact person', email: 'Contact email',
  phone: 'Contact phone', lei: 'LEI (optional)',
  category: 'What will you supply?', spend: 'Expected spend per year (USD)',
}
export const labelOf = (key, country) => countryLabel(country, key) || LABELS[key] || key

// The same submission JSON the backend reads, from `get(key)` (a trimmed string, or null when empty). Only the
// fields of `country` go in: the server refuses another country's fields.
export function buildSubmission(get, country) {
  const bank = { account_holder: get('account_holder'), bank_name: get('bank_name') }
  for (const f of bankFields(country)) bank[f.key] = get(f.key)
  const tax = { tax_id: get('tax_id') }
  for (const f of taxFields(country)) tax[f.key] = get(f.key)
  const company = {
    legal_name: get('legal_name'), trade_name: get('trade_name'), entity_type: get('entity_type'), country: country || null,
    lei: get('lei'),
    address: { line1: get('line1'), city: get('city'), state: get('state'), postal_code: get('postal_code'), country: country || null },
  }
  for (const f of companyFields(country)) company[f.key] = get(f.key)
  return {
    company,
    tax,
    bank,
    contact: { name: get('contact_name'), email: get('email'), phone: get('phone') },
    category: get('category'),
    annual_spend_usd: get('spend') ? Number(get('spend')) : null,
  }
}

