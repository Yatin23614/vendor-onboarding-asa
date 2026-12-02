// Format hints for the vendor form: the same format rules as the server (backend/app/ids.py validators and
// checks.check_formats), so a typo is pointed out before sending instead of after. Hints only: the server still
// decides. tests/test_frontend_rules.py runs these against the Python validators on the same values.
import { phoneOk } from './phone.js'

const ALPHABET = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'
const clean = (raw) => (raw || '').toString().replace(/[\s\-./]/g, '').toUpperCase()

const PAN_HOLDER = 'CPFHATBLJG'
const GST_STATE_CODES = new Set([...Array.from({ length: 38 }, (_, i) => String(i + 1).padStart(2, '0')), '97', '99'])
const ACCOUNT_DIGITS = [9, 18] // Indian bank account numbers (ids.ACCOUNT_DIGITS)
// Exact account-number lengths by the first four letters of the IFSC (ids.BANK_ACCOUNT_LENGTHS, kept in step by
// tests/test_frontend_rules.py). Empty until each entry has a public source; see ids.py.
export const BANK_ACCOUNT_LENGTHS = {}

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

// Each returns a problem code (as the server's) or null. India only (ADR-0009).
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
  ifsc: (raw) => (/^[A-Z]{4}0[A-Z0-9]{6}$/.test(clean(raw)) ? null : 'pattern'),
  account_number(raw) {
    const v = clean(raw)
    const [low, high] = ACCOUNT_DIGITS
    return /^\d+$/.test(v) && v.length >= low && v.length <= high ? null : 'pattern'
  },
  lei(raw) {
    const v = clean(raw)
    if (!/^[A-Z0-9]{20}$/.test(v)) return 'pattern'
    return mod97(v) !== 1 ? 'checksum' : null
  },
}

export const TAX_LABEL = 'GSTIN'
const TAX_EXAMPLE = '27AAPCB1234F1Z5 (15 characters)'
const TAX_PROBLEMS = {
  length: 'has the wrong number of characters', pattern: 'is not in the right format',
  state_code: "starts with a state code that doesn't exist", pan_type: "contains a PAN that isn't valid",
  checksum: "has a typing mistake (its check digit doesn't match)", prefix: "doesn't start the way it should",
}
const BANK_HINTS = {
  ifsc: 'It is 11 characters, like SFHB0001234.',
  account_number: 'It should be 9 to 18 digits.',
}
// Other Indian numbers sometimes typed where the GSTIN goes (ids.detect_other_id).
const OTHER_ID_NAMES = { pan: 'PAN', cin: 'company registration number (CIN)', udyam: 'Udyam registration number' }

// Which other Indian number this value is, when it is not a GSTIN: 'pan', 'cin', 'udyam' or null.
export function detectOtherId(raw) {
  const v = clean(raw)
  if (VALIDATORS.pan(v) === null) return 'pan'
  if (/^[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}$/.test(v)) return 'cin'
  if (/^UDYAM[A-Z]{2}\d{2}\d{7}$/.test(v)) return 'udyam'
  return null
}

// The format problem of one form field, in the server's words, or null. Empty values are left to "Required".
export function formatProblem(key, value) {
  const raw = (value ?? '').toString()
  if (!raw.trim()) return null
  if (key === 'tax_id') {
    const problem = VALIDATORS.gstin(raw)
    if (!problem) return null
    const other = detectOtherId(raw)
    if (other) {
      return `This is your ${OTHER_ID_NAMES[other]}, not your GSTIN. Your GSTIN is on your GST registration certificate and looks like ${TAX_EXAMPLE}${other === 'pan' ? ' (your PAN is characters 3 to 12 of it).' : '.'}`
    }
    return `This GSTIN ${TAX_PROBLEMS[problem]}. It should look like ${TAX_EXAMPLE}.`
  }
  if (key === 'pan') return VALIDATORS.pan(raw) ? 'Please check your PAN. It is 10 characters, like AAPCB1234F.' : null
  if (key in BANK_HINTS) {
    const problem = VALIDATORS[key](raw)
    return problem ? `This is not in the right format. ${BANK_HINTS[key]}` : null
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

// A gentle hint, never a block: a well-formed account number whose length its bank doesn't use (the server sends
// it to a reviewer, it never asks the vendor). Null when the bank isn't in the table.
export function accountLengthHint(ifsc, account, table = BANK_ACCOUNT_LENGTHS) {
  const code = clean(ifsc)
  const digits = clean(account)
  if (VALIDATORS.ifsc(code) || VALIDATORS.account_number(digits)) return null
  const lengths = table[code.slice(0, 4)]
  if (!lengths || lengths.includes(digits.length)) return null
  return `Account numbers at this bank usually have ${lengths.join(' or ')} digits. Please check it; you can still send it.`
}

// The keys of a step whose format is checked.
export const FORMAT_KEYS = ['tax_id', 'pan', 'ifsc', 'account_number', 'lei', 'email', 'phone']

// {key: message} for every format problem among `keys`.
export function formatProblems(keys, form) {
  const out = {}
  for (const key of keys) {
    if (!FORMAT_KEYS.includes(key)) continue
    const problem = formatProblem(key, form[key])
    if (problem) out[key] = problem
  }
  return out
}
