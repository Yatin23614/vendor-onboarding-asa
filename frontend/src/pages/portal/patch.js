// The correction a vendor sends: only the fields they filled in, in the nested shape the server merges.
import { formatProblem } from '../../formats.js'

export const FIELDS = [
  // [group, key, label, kind]; group '' is the top level, 'company.address' is nested
  ['company', 'legal_name', 'Legal company name'], ['company', 'trade_name', 'Trade name (if different)'],
  ['company', 'entity_type', 'Type of business', 'entity'],
  ['company.address', 'line1', 'Registered address'], ['company.address', 'city', 'City'],
  ['company.address', 'state', 'State / region'], ['company.address', 'postal_code', 'Postal code'],
  ['tax', 'tax_id', 'Tax ID'], ['tax', 'pan', 'PAN'],
  ['bank', 'account_holder', 'Account holder name'], ['bank', 'bank_name', 'Bank name'],
  ['bank', 'account_number', 'Account number'], ['bank', 'iban', 'IBAN'], ['bank', 'sort_code', 'Sort code'],
  ['bank', 'routing_number', 'ABA routing number'], ['bank', 'ifsc', 'IFSC code'], ['bank', 'swift', 'BIC / SWIFT'],
  ['contact', 'name', 'Contact person'], ['contact', 'email', 'Contact email', 'email'],
  ['contact', 'phone', 'Contact phone', 'tel'],
  ['', 'category', 'What will you supply?', 'category'], ['', 'annual_spend_usd', 'Expected spend per year (USD)', 'number'],
]

export const slot = (group, key) => `${group}.${key}`

export function buildPatch(values) {
  const patch = {}
  for (const [group, key, , kind] of FIELDS) {
    const raw = (values[slot(group, key)] || '').toString().trim()
    if (!raw) continue
    const value = kind === 'number' ? Number(raw) : raw
    let node = patch
    for (const part of group ? group.split('.') : []) node = node[part] ||= {}
    node[key] = value
  }
  return patch
}

// A server path ("tax.tax_id", "category", from the run's asked_fields) as the form's slot ("tax.tax_id", ".category").
export const slotOfPath = (path) => slot(path.split('.').slice(0, -1).join('.'), path.split('.').pop())

// The correction fields whose format the first form also checks, and the key formats.js knows each by.
const FORMAT_KEY = {
  'tax.tax_id': 'tax_id', 'tax.pan': 'pan', 'bank.iban': 'iban', 'bank.ifsc': 'ifsc', 'bank.routing_number': 'routing_number',
  'bank.sort_code': 'sort_code', 'bank.account_number': 'account_number', 'contact.email': 'email', 'contact.phone': 'phone',
}

// The format hint for one correction field, in the server's words, or null. Without the country, the tax ID, PAN
// and account number get none (their rules depend on it); IBAN, IFSC, routing number, sort code, email and phone
// do not need it.
export function correctionHint(group, key, value, country) {
  const formatKey = FORMAT_KEY[`${group}.${key}`]
  return formatKey ? formatProblem(formatKey, value, country) : null
}
