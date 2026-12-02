// The form fields a vendor's details are typed into. The staff "fill in a submission" form and the vendor portal
// both use these, so the labels, the per-country bank fields and the submission shape live in one place.
import { COUNTRIES, DOC_LABELS } from '../api.js'
import { PHONE_HINT } from '../phone.js'

export const BANK_FIELDS = {
  IN: [['account_number', 'Account number'], ['ifsc', 'IFSC code']],
  US: [['account_number', 'Account number'], ['routing_number', 'ABA routing number']],
  GB: [['account_number', 'Account number'], ['sort_code', 'Sort code'], ['iban', 'IBAN (optional)']],
  DE: [['iban', 'IBAN'], ['swift', 'BIC / SWIFT']],
}
export const TAX_LABEL = { IN: 'GSTIN', US: 'EIN', GB: 'UK VAT number', DE: 'USt-IdNr. (VAT ID)' }
export const ENTITY_TYPES = [['company', 'Company'], ['llp', 'LLP'], ['partnership', 'Partnership'], ['sole_proprietor', 'Sole proprietor']]
export const CATEGORIES = [
  ['software', 'Software'], ['professional_services', 'Professional services'], ['goods', 'Goods'],
  ['logistics', 'Logistics'], ['facilities', 'Facilities (on-site work)'],
]

// One label per form key (the key is the name of the input).
export const LABELS = {
  legal_name: 'Legal company name', trade_name: 'Trade name (if different)', entity_type: 'Type of business',
  country: 'Country of registration', line1: 'Registered address', city: 'City', state: 'State / region',
  postal_code: 'Postal code', pan: 'PAN', account_holder: 'Account holder name', bank_name: 'Bank name',
  account_number: 'Account number', ifsc: 'IFSC code', routing_number: 'ABA routing number', sort_code: 'Sort code',
  iban: 'IBAN', swift: 'BIC / SWIFT', contact_name: 'Contact person', email: 'Contact email', phone: 'Contact phone',
  registration_number: 'Company number (Companies House)', lei: 'LEI (optional)',
  category: 'What will you supply?', spend: 'Expected spend per year (USD)',
}
export const labelOf = (key, country) =>
  key === 'tax_id' ? TAX_LABEL[country] || 'Tax ID'
    : (BANK_FIELDS[country] || []).find(([k]) => k === key)?.[1].replace(' (optional)', '') || LABELS[key] || key

const none = {}

// The fields every submission needs (they get a * and aria-required). It mirrors checks.required_fields
// and the portal's steps.js; the staff form uses it too, so both forms mark the same fields.
const OPTIONAL = new Set(['trade_name', 'state', 'registration_number', 'lei', 'spend', 'bank_name', 'swift'])
export const isRequired = (key, country) => !OPTIONAL.has(key) && !(country === 'GB' && key === 'iban')
const star = (country) => (key) => ({ required: isRequired(key, country) })

// The star is for the eye only: aria-required already tells a screen reader.
const Req = ({ show }) => (show ? <span className="req" aria-hidden="true"> *</span> : null)

// A text box. With `value` and `onChange` it is controlled (the portal); without them it is left to the browser
// (the staff form reads it back with FormData). `error` is shown next to the field.
// `asked` (the correction form): a line saying we asked about this field. Until something is typed in, the box is
// marked invalid and the line is read out with it.
const ids = (...parts) => parts.filter(Boolean).join(' ') || undefined
const classes = (wide, asked, error) => `field${wide ? ' wide' : ''}${asked ? ' asked' : ''}${error ? ' has-error' : ''}`
const AskedLine = ({ id, asked }) => (asked ? <p className="field-asked" id={`${id}-asked`}>{asked}</p> : null)

export function Field({ name, label, type = 'text', wide, error, required, hint, asked, ...rest }) {
  const id = `f-${name}`
  const open = asked && !(rest.value ?? '').toString().trim()
  return (
    <div className={classes(wide, asked, error)}>
      <label>
        <span>{label}<Req show={required} /></span>
        <input id={id} name={name} type={type} autoComplete="off" aria-required={required || undefined}
               aria-invalid={error || open ? true : undefined}
               aria-describedby={ids(asked && `${id}-asked`, error ? `${id}-error` : hint && `${id}-hint`)}
               inputMode={type === 'number' ? 'decimal' : undefined} {...rest} />
      </label>
      <AskedLine id={id} asked={asked} />
      {hint && !error && <p className="field-hint" id={`${id}-hint`}>{hint}</p>}
      {error && <p className="field-error" id={`${id}-error`}>{error}</p>}
    </div>
  )
}

export function Select({ name, label, options, placeholder, wide, error, required, asked, ...rest }) {
  const id = `f-${name}`
  const open = asked && !rest.value
  return (
    <div className={classes(wide, asked, error)}>
      <label>
        <span>{label}<Req show={required} /></span>
        <select id={id} name={name} aria-required={required || undefined} aria-invalid={error || open ? true : undefined}
                aria-describedby={ids(asked && `${id}-asked`, error && `${id}-error`)} {...rest}>
          {placeholder && <option value="">{placeholder}</option>}
          {options.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
        </select>
      </label>
      <AskedLine id={id} asked={asked} />
      {error && <p className="field-error" id={`${id}-error`}>{error}</p>}
    </div>
  )
}

// `children` sits under the chosen file (the portal's live check result); `describedBy` ties it to the input.
export function FileField({ name, label, required, error, note, chosen, onRemove, asked, describedBy, children, ...rest }) {
  const id = `f-${name}`
  const open = asked && !chosen
  return (
    <div className={classes(true, asked, error)}>
      <label>
        <span>{label}<Req show={required} /></span>
        <input id={id} type="file" name={name} accept="application/pdf" aria-required={required || undefined} aria-invalid={error || open ? true : undefined}
               aria-describedby={ids(asked && `${id}-asked`, error ? `${id}-error` : note && `${id}-note`, describedBy)} {...rest} />
      </label>
      <AskedLine id={id} asked={asked} />
      {note && <p className="field-hint" id={`${id}-note`}>{note}</p>}
      {chosen && (
        <p className="field-chosen">
          {/* The input's own value is cleared too, or choosing the same file again would fire no change. */}
          {chosen} <button type="button" className="link" onClick={() => {
            const input = document.getElementById(id)
            if (input) input.value = ''
            onRemove?.()
          }}>Remove</button>
        </p>
      )}
      {error && <p className="field-error" id={`${id}-error`}>{error}</p>}
      {children}
    </div>
  )
}

// `bind(key)` gives {value, onChange, error, required} for a key (the portal); the staff form passes nothing.
export function CompanyFields({ country, setCountry, bind = star(country) }) {
  return (
    <>
      <Field name="legal_name" label={LABELS.legal_name} {...bind('legal_name')} />
      <Field name="trade_name" label={LABELS.trade_name} {...bind('trade_name')} />
      <Select name="entity_type" label={LABELS.entity_type} options={ENTITY_TYPES} required
              {...(bind('entity_type').value === undefined ? { defaultValue: 'company' } : bind('entity_type'))} />
      <Select name="country" label={LABELS.country} options={Object.entries(COUNTRIES)} required value={country}
              onChange={(e) => setCountry(e.target.value)} />
      <Field name="line1" label={LABELS.line1} wide {...bind('line1')} />
      <Field name="city" label={LABELS.city} {...bind('city')} />
      <Field name="state" label={LABELS.state} {...bind('state')} />
      <Field name="postal_code" label={LABELS.postal_code} {...bind('postal_code')} />
      {country === 'GB' && (
        <Field name="registration_number" label={LABELS.registration_number} {...bind('registration_number')}
               hint="8 characters, on your certificate of incorporation, e.g. 00000006 or SC123456." />
      )}
      <Field name="lei" label={LABELS.lei} {...bind('lei')}
             hint="Legal Entity Identifier: 20 letters and numbers. Leave it empty if you don't have one." />
    </>
  )
}

export function TaxFields({ country, bind = star(country) }) {
  return (
    <>
      <Field name="tax_id" label={TAX_LABEL[country]} {...bind('tax_id')} />
      {country === 'IN' && <Field name="pan" label={LABELS.pan} {...bind('pan')} />}
    </>
  )
}

export function BankFields({ country, bind = star(country) }) {
  return (
    <>
      <Field name="account_holder" label={LABELS.account_holder} {...bind('account_holder')} />
      <Field name="bank_name" label={LABELS.bank_name} {...bind('bank_name')} />
      {BANK_FIELDS[country].map(([key, label]) => <Field key={`${country}-${key}`} name={key} label={label} {...bind(key)} />)}
    </>
  )
}

export function ContactFields({ bind = star() }) {
  return (
    <>
      <Field name="contact_name" label={LABELS.contact_name} {...bind('contact_name')} />
      <Field name="email" label={LABELS.email} type="email" {...bind('email')} />
      <Field name="phone" label={LABELS.phone} type="tel" maxLength={40}
             hint={`We call this number to confirm any change to your bank details. ${PHONE_HINT}`} {...bind('phone')} />
      <Select name="category" label={LABELS.category} options={CATEGORIES} placeholder="Choose…"
              {...(bind('category').value === undefined ? { defaultValue: '' } : bind('category'))} />
      <Field name="spend" label={LABELS.spend} type="number" {...bind('spend')} />
    </>
  )
}

// The same submission JSON the backend reads, from `get(key)` (a trimmed string, or null when empty).
export function buildSubmission(get, country) {
  const bank = { account_holder: get('account_holder'), bank_name: get('bank_name'), bank_country: country }
  for (const [key] of BANK_FIELDS[country]) bank[key] = get(key)
  return {
    company: {
      legal_name: get('legal_name'), trade_name: get('trade_name'), entity_type: get('entity_type'), country,
      registration_number: country === 'GB' ? get('registration_number') : null, lei: get('lei'),
      address: { line1: get('line1'), city: get('city'), state: get('state'), postal_code: get('postal_code'), country },
    },
    tax: { tax_id: get('tax_id'), pan: country === 'IN' ? get('pan') : null },
    bank,
    contact: { name: get('contact_name'), email: get('email'), phone: get('phone') },
    category: get('category'),
    annual_spend_usd: get('spend') ? Number(get('spend')) : null,
  }
}

// The multipart body: the submission JSON plus every attached PDF. `fileOf(docType)` gives a File or null.
export function buildBody(submission, fileOf) {
  const body = new FormData()
  body.append('submission', JSON.stringify(submission))
  for (const docType of Object.keys(DOC_LABELS)) {
    const file = fileOf(docType)
    if (file && file.size) body.append(docType, file)
  }
  return body
}
