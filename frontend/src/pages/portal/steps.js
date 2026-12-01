// The steps of the vendor form, in the order the vendor sees them. The first five ids are the same as
// `backend/app/pet/steps.py` STEPS, because the helper reads `{step, form}` and calls /api/pet/hint with them.
//
// `form` is one flat object, keyed like the inputs (legal_name, tax_id, account_number, ...), plus `country`.
// The attached files are kept next to it as `files` ({document type: File}). Both live in React state only.
import { COUNTRIES, DOC_LABELS } from '../../api.js'
import { BANK_FIELDS, buildSubmission, labelOf } from '../../components/VendorFields.jsx'

// `intro` is the one line Pip (the helper pet) says when a step opens. Pip only guides: it never says a step
// will pass or fail.
export const STEPS = [
  { id: 'company', label: 'Company', intro: "Hi, I'm Pip. Tell me about your company and I'll point out anything that looks off." },
  { id: 'tax', label: 'Tax', intro: 'Type your tax ID as it appears on your tax certificate. I can spot a typo.' },
  { id: 'bank', label: 'Bank', intro: 'The account holder should match your company name. Ask me if you are unsure what to enter.' },
  { id: 'contact', label: 'Contact and spend', intro: 'Who should we write to? Use an address you check often.' },
  { id: 'documents', label: 'Documents', intro: 'Attach each PDF in its own box. Ask me which ones your company needs.' },
  { id: 'review', label: 'Check and send', intro: 'Take a last look. Nothing is sent until you press Send for checking.' },
]
export const STEP_IDS = STEPS.map((s) => s.id)

export const MAX_FILE_BYTES = 10 * 1024 * 1024
export const INSURANCE_CATEGORIES = ['logistics', 'facilities']
export const INSURANCE_SPEND_USD = 250000

export const EMPTY_FORM = { country: 'IN', entity_type: 'company' }

const text = (form, key) => (form[key] ?? '').toString().trim()

// Mirrors checks.required_fields: the keys that must be filled in this step for this country.
export function requiredKeys(stepId, form) {
  const country = form.country
  if (stepId === 'company') return ['legal_name', 'entity_type', 'line1', 'city', 'postal_code']
  if (stepId === 'tax') return country === 'IN' ? ['tax_id', 'pan'] : ['tax_id']
  if (stepId === 'contact') return ['contact_name', 'email', 'category']
  if (stepId === 'bank') {
    const bank = { IN: ['account_number', 'ifsc'], US: ['account_number', 'routing_number'], DE: ['iban'],
      GB: text(form, 'iban') ? [] : ['account_number', 'sort_code'] }[country] || []
    return ['account_holder', ...bank]
  }
  return []
}

// Mirrors checks.insurance_reason, in words for the vendor. null when insurance is not needed.
export function insuranceReason(form) {
  if (INSURANCE_CATEGORIES.includes(form.category)) return 'Logistics and facilities suppliers work on our sites or carry our goods.'
  if ((Number(text(form, 'spend')) || 0) >= INSURANCE_SPEND_USD) {
    return `Your expected spend is over $${INSURANCE_SPEND_USD.toLocaleString('en-US')} a year.`
  }
  return null
}

// Mirrors checks.required_documents: which documents this company has to send.
export function requiredDocuments(form) {
  const docs = ['tax_certificate', 'bank_letter']
  if (['company', 'llp'].includes(form.entity_type)) docs.splice(1, 0, 'incorporation_certificate')
  if (insuranceReason(form)) docs.push('insurance_certificate')
  return docs
}

// What is missing in a step: {key: 'Required'}. Next is blocked by it; the server rules decide everything else.
export function missing(stepId, form, files) {
  const out = {}
  for (const key of requiredKeys(stepId, form)) if (!text(form, key)) out[key] = 'Required'
  if (stepId === 'documents') for (const doc of requiredDocuments(form)) if (!files[doc]) out[doc] = 'Required'
  return out
}

// A browser-side look at one chosen file. Returns a plain sentence, or null when it is fine.
export function fileProblem(file) {
  if (!file) return null
  if (file.type !== 'application/pdf' && !/\.pdf$/i.test(file.name)) return `"${file.name}" is not a PDF. Choose a PDF file.`
  if (file.size > MAX_FILE_BYTES) return `"${file.name}" is larger than 10 MB. Choose a smaller file.`
  return null
}

// True when the vendor has typed or attached anything (the defaults do not count).
export function hasValues(form, files) {
  return Object.keys(files).length > 0 ||
    Object.keys(form).some((key) => !['country', 'entity_type'].includes(key) && text(form, key))
}

// The submission JSON the portal route reads.
export const toSubmission = (form) => buildSubmission((key) => text(form, key) || null, form.country)

// The form values back from a saved draft (the inverse of toSubmission). Missing values stay missing.
export function fromSubmission(data) {
  const d = data || {}
  const c = d.company || {}
  const a = c.address || {}
  const b = d.bank || {}
  const t = d.tax || {}
  const k = d.contact || {}
  const pairs = {
    country: c.country, entity_type: c.entity_type, legal_name: c.legal_name, trade_name: c.trade_name,
    registration_number: c.registration_number, lei: c.lei,
    line1: a.line1, city: a.city, state: a.state, postal_code: a.postal_code,
    tax_id: t.tax_id, pan: t.pan,
    account_holder: b.account_holder, bank_name: b.bank_name, account_number: b.account_number, iban: b.iban,
    ifsc: b.ifsc, routing_number: b.routing_number, sort_code: b.sort_code, swift: b.swift,
    contact_name: k.name, email: k.email, phone: k.phone, category: d.category,
    spend: d.annual_spend_usd == null ? null : String(d.annual_spend_usd),
  }
  const out = { ...EMPTY_FORM }
  for (const [key, value] of Object.entries(pairs)) if (value != null && value !== '') out[key] = value
  return out
}

// "Saved at 14:05": the draft's time as the vendor's own clock reads it.
export const clock = (iso) => new Date(iso).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
export const savedAt = (iso) => `Saved at ${clock(iso)}`

// The `form` the hint route expects (backend/app/pet/steps.py normalize_form): the submission shape plus
// `documents`, the NAMES of the attached document types. Nothing else leaves the browser.
export function hintForm(form, files) {
  return { ...toSubmission(form), documents: Object.keys(files).filter((doc) => files[doc] && DOC_LABELS[doc]).sort() }
}

// The body for POST /api/pet/hint.
export const hintPayload = (step, form, files) => ({ step, form: hintForm(form, files) })

const mask = (value) => (value.length > 4 ? '•'.repeat(value.length - 4) + value.slice(-4) : value)
const ENTITY = { company: 'Company', llp: 'LLP', partnership: 'Partnership', sole_proprietor: 'Sole proprietor' }
const CATEGORY = { software: 'Software', professional_services: 'Professional services', goods: 'Goods',
  logistics: 'Logistics', facilities: 'Facilities (on-site work)' }

// Every value, grouped by step, for the "Check and send" step. Account numbers show only the last 4.
export function summary(form, files) {
  const country = form.country
  const rows = (keys) => keys.filter((k) => text(form, k)).map((k) => {
    let value = text(form, k)
    if (['account_number', 'iban'].includes(k)) value = mask(value)
    if (k === 'entity_type') value = ENTITY[value] || value
    if (k === 'category') value = CATEGORY[value] || value
    if (k === 'spend') value = `$${Number(value).toLocaleString('en-US')}`
    return [labelOf(k, country), value]
  })
  const bankKeys = ['account_holder', 'bank_name', ...BANK_FIELDS[country].map(([k]) => k)]
  return [
    { step: 'company', title: 'Company',
      rows: [['Country of registration', COUNTRIES[country]], ...rows(['legal_name', 'trade_name', 'entity_type', 'line1', 'city', 'state', 'postal_code',
        ...(country === 'GB' ? ['registration_number'] : []), 'lei'])] },
    { step: 'tax', title: 'Tax', rows: rows(country === 'IN' ? ['tax_id', 'pan'] : ['tax_id']) },
    { step: 'bank', title: 'Bank', rows: rows(bankKeys) },
    { step: 'contact', title: 'Contact and spend', rows: rows(['contact_name', 'email', 'phone', 'category', 'spend']) },
    { step: 'documents', title: 'Documents',
      rows: Object.keys(DOC_LABELS).filter((d) => files[d]).map((d) => [DOC_LABELS[d], files[d].name]) },
  ]
}
