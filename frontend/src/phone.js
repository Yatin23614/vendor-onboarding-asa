// The same phone rule as the server (backend/app/checks.py phone_ok), so the form and the server agree:
// 7 to 15 digits, a + only at the start, at most one pair of brackets, one space, dot or dash between digits.
const PHONE_RE = /^\+?(?:\d|\(\d{1,5}\))(?:[ .-]?(?:\d|\(\d{1,5}\)))*$/
export const PHONE_HINT = '7 to 15 digits. Spaces, dashes, dots, one pair of brackets and a + at the start are fine.'

// As the server stores a phone (schema.tidy_phone): runs of spaces or tabs become one space, ends trimmed.
export function tidyPhone(value) {
  return (value || '').replace(/[ \t]+/g, ' ').trim()
}

export function phoneOk(value) {
  const text = tidyPhone(value)
  if (!PHONE_RE.test(text) || (text.match(/\(/g) || []).length > 1) return false
  const digits = text.replace(/\D/g, '')
  return digits.length >= 7 && digits.length <= 15 && new Set(digits).size > 1
}
