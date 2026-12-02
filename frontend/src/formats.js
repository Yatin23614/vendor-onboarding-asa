// Format hints for the vendor form: the same format rules as the server (backend/app/ids.py validators and
// checks.check_formats), so a typo is pointed out before sending instead of after. Hints only: the server still
// decides. tests/test_frontend_rules.py runs these against the Python validators on the same values.
import { phoneOk } from './phone.js'

const ALPHABET = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'
const clean = (raw) => (raw || '').toString().replace(/[\s\-./]/g, '').toUpperCase()

const PAN_HOLDER = 'CPFHATBLJG'
const GST_STATE_CODES = new Set([...Array.from({ length: 38 }, (_, i) => String(i + 1).padStart(2, '0')), '97', '99'])
const EIN_BAD_PREFIXES = new Set(['00', '07', '08', '09', '17', '18', '19', '28', '29', '49', '69', '70', '78', '79', '89', '96', '97'])
const IBAN_LENGTHS = { DE: 22, GB: 22, FR: 27, NL: 18, ES: 24, IT: 27, IE: 22, CH: 21, AE: 23 }
const ACCOUNT_LENGTHS = { IN: [9, 18], US: [4, 17], GB: [8, 8] }

// A long number written in base-36 digits, mod 97, without BigInt rounding trouble.
function mod97(text) {
  let rest = 0
  for (const ch of text) for (const d of String(ALPHABET.indexOf(ch))) rest = (rest * 10 + Number(d)) % 97
  return rest
}

function gstinCheckChar(first14) {
  let total = 0
  for (let i = 0; i < first14.length; i++) {
    const product = ALPHABET.indexOf(first14[i]) * (i % 2 === 0 ? 1 : 2)
    total += Math.floor(product / 36) + (product % 36)
  }
  return ALPHABET[(36 - (total % 36)) % 36]
}

function deVatCheckDigit(first8) {
  let product = 10
  for (const d of first8) {
    const total = (Number(d) + product) % 10 || 10
    product = (2 * total) % 11
  }
  const check = 11 - product
  return check === 10 ? 0 : check
}

// Each returns a problem code (as the server's) or null.
export const VALIDATORS = {
  gstin(raw) {
    const v = clean(raw)
    if (v.length !== 15) return 'length'
    if (!/^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$/.test(v)) return 'pattern'
    if (!GST_STATE_CODES.has(v.slice(0, 2))) return 'state_code'
    if (!PAN_HOLDER.includes(v[5])) return 'pan_type'
    if (gstinCheckChar(v.slice(0, 14)) !== v[14]) return 'checksum'
    return null
  },
  pan(raw) {
    const v = clean(raw)
    if (!/^[A-Z]{5}\d{4}[A-Z]$/.test(v)) return 'pattern'
    if (!PAN_HOLDER.includes(v[3])) return 'pan_type'
    return null
  },
  ein(raw) {
    const v = clean(raw)
    if (!/^\d{9}$/.test(v)) return 'pattern'
    if (EIN_BAD_PREFIXES.has(v.slice(0, 2))) return 'prefix'
    return null
  },
  gb_vat(raw) {
    const v = clean(raw)
    if (!v.startsWith('GB')) return 'prefix'
    const digits = v.slice(2)
    if (!/^\d{9}$/.test(digits)) return 'pattern'
    let total = 0
    for (let i = 0; i < 7; i++) total += Number(digits[i]) * (8 - i)
    const check = Number(digits.slice(7))
    if ((total + check) % 97 !== 0 && (total + check + 55) % 97 !== 0) return 'checksum'
    return null
  },
  de_vat(raw) {
    const v = clean(raw)
    if (!v.startsWith('DE')) return 'prefix'
    const digits = v.slice(2)
    if (!/^[1-9]\d{8}$/.test(digits)) return 'pattern'
    if (deVatCheckDigit(digits.slice(0, 8)) !== Number(digits[8])) return 'checksum'
    return null
  },
  iban(raw) {
    const v = clean(raw)
    if (!/^[A-Z]{2}\d{2}[A-Z0-9]{8,30}$/.test(v)) return 'pattern'
    const expected = IBAN_LENGTHS[v.slice(0, 2)]
    if (expected && v.length !== expected) return 'length'
    if (mod97(v.slice(4) + v.slice(0, 4)) !== 1) return 'checksum'
    return null
  },
  ifsc: (raw) => (/^[A-Z]{4}0[A-Z0-9]{6}$/.test(clean(raw)) ? null : 'pattern'),
  routing_number(raw) {
    const v = clean(raw)
    if (!/^\d{9}$/.test(v)) return 'pattern'
    const d = [...v].map(Number)
    return (3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + (d[2] + d[5] + d[8])) % 10 ? 'checksum' : null
  },
  sort_code: (raw) => (/^\d{6}$/.test(clean(raw)) ? null : 'pattern'),
  account_number(raw, country) {
    const v = clean(raw)
    const [low, high] = ACCOUNT_LENGTHS[country] || [4, 34]
    return /^\d+$/.test(v) && v.length >= low && v.length <= high ? null : 'pattern'
  },
  registration_number: (raw) => (/^([0-9]{8}|[A-Z]{2}[0-9]{6})$/.test((raw || '').trim().toUpperCase()) ? null : 'pattern'),
  lei(raw) {
    const v = clean(raw)
    if (!/^[A-Z0-9]{20}$/.test(v)) return 'pattern'
    return mod97(v) !== 1 ? 'checksum' : null
  },
}

const TAX = { IN: 'gstin', US: 'ein', GB: 'gb_vat', DE: 'de_vat' }
const TAX_LABEL = { IN: 'GSTIN', US: 'EIN', GB: 'UK VAT number', DE: 'German VAT ID (USt-IdNr.)' }
const COUNTRY_NAMES = { IN: 'India', US: 'the United States', GB: 'the United Kingdom', DE: 'Germany' }
const TAX_EXAMPLES = {
  IN: '27AAPCB1234F1Z5 (15 characters)', US: '12-3456789 (9 digits)',
  GB: 'GB 123 4567 89 (GB + 9 digits)', DE: 'DE123456789 (DE + 9 digits)',
}
const TAX_PROBLEMS = {
  length: 'has the wrong number of characters', pattern: 'is not in the right format',
  state_code: "starts with a state code that doesn't exist", pan_type: "contains a PAN that isn't valid",
  checksum: "has a typing mistake (its check digit doesn't match)", prefix: "doesn't start the way it should",
}
const BANK_HINTS = {
  iban: 'It should be the 2-letter country code, 2 check digits and the account (e.g. DE89 3704 ...).',
  ifsc: 'It is 11 characters, like SFHB0001234.',
  routing_number: 'It is 9 digits, printed at the bottom left of a cheque.',
  sort_code: 'It is 6 digits, like 20-00-00.',
  account_number: 'Please check the number of digits.',
}

// Which country's tax ID this value fully matches (checks.detect_tax_country), or null.
export function detectTaxCountry(raw) {
  return Object.keys(TAX).find((c) => VALIDATORS[TAX[c]](raw) === null) || null
}

// The format problem of one form field, in the server's words, or null. Empty values are left to "Required".
export function formatProblem(key, value, country) {
  const raw = (value ?? '').toString()
  if (!raw.trim()) return null
  if (key === 'tax_id') {
    if (!TAX[country]) return null
    const problem = VALIDATORS[TAX[country]](raw)
    if (!problem) return null
    const other = detectTaxCountry(raw)
    if (other && other !== country) {
      return `This is a ${TAX_LABEL[other]} from ${COUNTRY_NAMES[other]}. Please give your ${TAX_LABEL[country]}, e.g. ${TAX_EXAMPLES[country]}, or correct your country.`
    }
    return `This ${TAX_LABEL[country]} ${TAX_PROBLEMS[problem]}. It should look like ${TAX_EXAMPLES[country]}.`
  }
  if (key === 'pan') return country === 'IN' && VALIDATORS.pan(raw) ? 'Please check your PAN. It is 10 characters, like AAPCB1234F.' : null
  if (key in BANK_HINTS) {
    if (key === 'account_number' && !ACCOUNT_LENGTHS[country]) return null
    const problem = VALIDATORS[key](raw, country)
    if (!problem) return null
    const what = problem === 'checksum' ? "has a typing mistake (its check digits don't match)" : 'is not in the right format'
    return `This ${what}. ${BANK_HINTS[key]}`
  }
  if (key === 'registration_number') {
    return country === 'GB' && VALIDATORS.registration_number(raw) ? 'Please check your company number; it should be 8 characters.' : null
  }
  if (key === 'lei') {
    const problem = VALIDATORS.lei(raw)
    if (!problem) return null
    return problem === 'checksum' ? "Please check your LEI; its last two characters are check digits that don't match."
      : 'Please check your LEI; it should be 20 letters and numbers.'
  }
  if (key === 'email') return raw.includes('@') ? null : 'Please give a valid contact email.'
  if (key === 'phone') return phoneOk(raw) ? null : 'Please check the phone number. It should have 7 to 15 digits (spaces and + - ( ) . are fine).'
  return null
}

// The keys of a step whose format is checked.
export const FORMAT_KEYS = ['tax_id', 'pan', 'iban', 'ifsc', 'routing_number', 'sort_code', 'account_number',
  'registration_number', 'lei', 'email', 'phone']

// {key: message} for every format problem among `keys`.
export function formatProblems(keys, form) {
  const out = {}
  for (const key of keys) {
    if (!FORMAT_KEYS.includes(key)) continue
    const problem = formatProblem(key, form[key], form.country)
    if (problem) out[key] = problem
  }
  return out
}
