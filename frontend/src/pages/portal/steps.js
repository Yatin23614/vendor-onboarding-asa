// The steps of the vendor form, in the order the vendor sees them. The first five ids are the same as
// `backend/app/pet/steps.py` STEPS, because the helper reads `{step, form}` and calls /api/pet/hint with them.
//
// `form` is one flat object, keyed like the inputs (country, legal_name, tax_id, account_number, ...). The country
// of registration is chosen first (ADR-0011); the tax, bank and document steps follow it.
// The attached files are kept next to it as `files` ({document type: File}). Both live in React state only.
import { DOC_LABELS } from '../../api.js'
import { buildSubmission, labelOf } from '../../components/vendorShape.js'
import { bankFields, companyFields, COUNTRY_CODES, COUNTRY_KEYS, countryName, docLabel, documentsOf, requiredCountryKeys, taxFields } from '../../countries.js'

// `intro` is the one line Pip (the helper pet) says when a step opens. Pip only guides: it never says a step
// will pass or fail.
export const STEPS = [
  { id: 'company', label: 'Company', intro: "Hi, I'm Pip. Tell me about your company and I'll point out anything that looks off." },
  { id: 'tax', label: 'Tax', intro: 'Type your tax ID exactly as it appears on your tax certificate. I can spot a typo.' },
  { id: 'bank', label: 'Bank', intro: 'The account holder should match your company name. Ask me if you are unsure what to enter.' },
  { id: 'contact', label: 'Contact and spend', intro: 'Who should we write to? Use an address you check often.' },
  { id: 'documents', label: 'Documents', intro: 'Attach each PDF in its own box. Ask me which ones your company needs.' },
  { id: 'review', label: 'Check and send', intro: 'Take a last look. Nothing is sent until you press Send for checking.' },
]
export const STEP_IDS = STEPS.map((s) => s.id)

// Pip's first line for a step, in the words of the vendor's country.
export function introFor(stepId, country) {
  const step = STEPS.find((s) => s.id === stepId)
  if (stepId === 'company') return "Hi, I'm Pip. Start with the country your company is registered in, then tell me about it. I'll point out anything that looks off."
  if (stepId === 'tax' && country === 'IN') return 'Type your GSTIN and PAN as they appear on your GST certificate. I can spot a typo.'
  if (stepId === 'tax' && country) {
    return `Type your ${taxFields(country)[0].label} exactly as it appears on your ${docLabel(country, 'tax_certificate')}. I can spot a typo.`
  }
  return step?.intro || ''
}

export const MAX_FILE_BYTES = 10 * 1024 * 1024
export const INSURANCE_CATEGORIES = ['logistics', 'facilities']
export const INSURANCE_SPEND_USD = 250000

export const EMPTY_FORM = { entity_type: 'company' }

const text = (form, key) => (form[key] ?? '').toString().trim()

// Mirrors checks.required_fields: the keys that must be filled in this step, for the form's country.
export function requiredKeys(stepId, form = {}) {
  const country = form.country
  if (stepId === 'company') return ['country', 'legal_name', 'entity_type', ...requiredCountryKeys(country, 'company', form), 'line1', 'city', 'postal_code']
  if (stepId === 'tax') return country ? requiredCountryKeys(country, 'tax', form) : ['tax_id']
  if (stepId === 'contact') return ['contact_name', 'email', 'category']
  if (stepId === 'bank') return ['account_holder', ...requiredCountryKeys(country, 'bank', form)]
  return []
}

// The keys of the form that belong to the country: its company, tax and bank fields.
export const ownKeys = (country) => [...companyFields(country), ...taxFields(country), ...bankFields(country)].map((f) => f.key)

// A new country: the fields that differ by country are cleared (and the IFSC-filled bank name). Returns the new
// form and the labels of what was cleared, for the notice. Files are cleared by the page (they live elsewhere).
export function changeCountry(form, country) {
  if (form.country === country) return { form, cleared: [] }
  const next = { ...form, country }
  const cleared = []
  for (const key of [...COUNTRY_KEYS, 'bank_name']) {
    if (text(form, key)) cleared.push(key)
    delete next[key]
  }
  if (!country) delete next.country
  return { form: next, cleared }
}

// Mirrors checks.insurance_reason, in words for the vendor. null when insurance is not needed.
export function insuranceReason(form) {
  if (INSURANCE_CATEGORIES.includes(form.category)) return 'Logistics and facilities suppliers work on our sites or carry our goods.'
  if ((Number(text(form, 'spend')) || 0) >= INSURANCE_SPEND_USD) {
    return `Your expected spend is over $${INSURANCE_SPEND_USD.toLocaleString('en-US')} a year.`
  }
  return null
}

// Mirrors checks.required_documents: which documents this company has to send, from its country's list.
export function requiredDocuments(form) {
  return documentsOf(form.country || 'IN').filter((d) =>
    d.when === 'always' || (d.when === 'entity' && (d.entities || []).includes(form.entity_type)) ||
    (d.when === 'insurance' && insuranceReason(form))).map((d) => d.key)
}

// The document slots of the form's country, required ones first.
export function documentSlots(form) {
  const required = requiredDocuments(form)
  const all = documentsOf(form.country || 'IN').map((d) => d.key)
  return [...required, ...all.filter((d) => !required.includes(d))]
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
    Object.keys(form).some((key) => key !== 'entity_type' && text(form, key))
}

// The submission JSON the portal route reads.
export const toSubmission = (form) => buildSubmission((key) => text(form, key) || null, form.country || null)

// The form values back from a saved draft (the inverse of toSubmission). Missing values stay missing. Only the
// fields of the draft's own country come back (a value of another country could not be sent anyway).
export function fromSubmission(data) {
  const d = data || {}
  const c = d.company || {}
  const a = c.address || {}
  const b = d.bank || {}
  const t = d.tax || {}
  const k = d.contact || {}
  const country = COUNTRY_CODES.includes(c.country) ? c.country : null
  const pairs = {
    country, entity_type: c.entity_type, legal_name: c.legal_name, trade_name: c.trade_name, lei: c.lei,
    registration_number: c.registration_number,
    line1: a.line1, city: a.city, state: a.state, postal_code: a.postal_code,
    tax_id: t.tax_id, pan: t.pan,
    account_holder: b.account_holder, bank_name: b.bank_name, account_number: b.account_number, ifsc: b.ifsc,
    routing_number: b.routing_number, sort_code: b.sort_code, iban: b.iban, swift: b.swift,
    contact_name: k.name, email: k.email, phone: k.phone, category: d.category,
    spend: d.annual_spend_usd == null ? null : String(d.annual_spend_usd),
  }
  const own = ownKeys(country)
  const out = { ...EMPTY_FORM }
  for (const [key, value] of Object.entries(pairs)) {
    if (value == null || value === '') continue
    if (COUNTRY_KEYS.includes(key) && !own.includes(key)) continue
    out[key] = value
  }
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
  const rows = (keys) => keys.filter((k) => text(form, k)).map((k) => {
    let value = text(form, k)
    if (k === 'account_number' || k === 'iban') value = mask(value.replace(/\s/g, ''))
    if (k === 'entity_type') value = ENTITY[value] || value
    if (k === 'category') value = CATEGORY[value] || value
    if (k === 'spend') value = `$${Number(value).toLocaleString('en-US')}`
    return [labelOf(k, country).replace(' (optional)', ''), value]
  })
  const country = form.country
  const keysOf = (fields) => fields.map((f) => f.key)
  const bankKeys = ['account_holder', 'bank_name', ...keysOf(bankFields(country))]
  return [
    { step: 'company', title: 'Company',
      rows: [['Country of registration', countryName(country) || 'Not chosen'],
        ...rows(['legal_name', 'trade_name', 'entity_type', ...keysOf(companyFields(country)), 'line1', 'city', 'state', 'postal_code', 'lei'])] },
    { step: 'tax', title: 'Tax', rows: rows(keysOf(taxFields(country))) },
    { step: 'bank', title: 'Bank', rows: rows(bankKeys) },
    { step: 'contact', title: 'Contact and spend', rows: rows(['contact_name', 'email', 'phone', 'category', 'spend']) },
    { step: 'documents', title: 'Documents',
      rows: Object.keys(DOC_LABELS).filter((d) => files[d]).map((d) => [docLabel(country, d), files[d].name]) },
  ]
}
