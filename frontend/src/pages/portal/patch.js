// The correction a vendor sends: only the fields they filled in, in the nested shape the server merges.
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
