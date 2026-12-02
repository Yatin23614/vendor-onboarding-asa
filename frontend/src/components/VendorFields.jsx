// The form fields a vendor's details are typed into. The staff "fill in a submission" form and the vendor portal
// both use these, so the labels, the bank fields and the submission shape live in one place.
// Every vendor is registered in India (ADR-0009): a GSTIN and a PAN, and an Indian bank account (IFSC).
import { DOC_LABELS } from '../api.js'
import { TAX_LABEL } from '../formats.js'
import { PHONE_HINT } from '../phone.js'

export { TAX_LABEL }
export const BANK_FIELDS = [['account_number', 'Account number'], ['ifsc', 'IFSC code']]
export const ENTITY_TYPES = [['company', 'Company'], ['llp', 'LLP'], ['partnership', 'Partnership'], ['sole_proprietor', 'Sole proprietor']]
export const CATEGORIES = [
  ['software', 'Software'], ['professional_services', 'Professional services'], ['goods', 'Goods'],
  ['logistics', 'Logistics'], ['facilities', 'Facilities (on-site work)'],
]

// One label per form key (the key is the name of the input).
export const LABELS = {
  legal_name: 'Legal company name', trade_name: 'Trade name (if different)', entity_type: 'Type of business',
  line1: 'Registered address', city: 'City', state: 'State / region',
  postal_code: 'Postal code', tax_id: TAX_LABEL, pan: 'PAN', account_holder: 'Account holder name', bank_name: 'Bank name',
  account_number: 'Account number', ifsc: 'IFSC code', contact_name: 'Contact person', email: 'Contact email',
  phone: 'Contact phone', lei: 'LEI (optional)',
  category: 'What will you supply?', spend: 'Expected spend per year (USD)',
}
export const labelOf = (key) => LABELS[key] || key

const none = {}

// The fields every submission needs (they get a * and aria-required). It mirrors checks.required_fields
// and the portal's steps.js; the staff form uses it too, so both forms mark the same fields.
const OPTIONAL = new Set(['trade_name', 'state', 'lei', 'spend', 'bank_name'])
export const isRequired = (key) => !OPTIONAL.has(key)
const star = () => (key) => ({ required: isRequired(key) })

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
export const INDIA_ONLY = 'We onboard businesses registered in India: the name as on your GST certificate.'

export function CompanyFields({ bind = star() }) {
  return (
    <>
      <Field name="legal_name" label={LABELS.legal_name} hint={INDIA_ONLY} {...bind('legal_name')} />
      <Field name="trade_name" label={LABELS.trade_name} {...bind('trade_name')} />
      <Select name="entity_type" label={LABELS.entity_type} options={ENTITY_TYPES} required
              {...(bind('entity_type').value === undefined ? { defaultValue: 'company' } : bind('entity_type'))} />
      <Field name="line1" label={LABELS.line1} wide {...bind('line1')} />
      <Field name="city" label={LABELS.city} {...bind('city')} />
      <Field name="state" label={LABELS.state} {...bind('state')} />
      <Field name="postal_code" label={LABELS.postal_code} {...bind('postal_code')} />
      <Field name="lei" label={LABELS.lei} {...bind('lei')}
             hint="Legal Entity Identifier: 20 letters and numbers. Leave it empty if you don't have one." />
    </>
  )
}

export function TaxFields({ bind = star() }) {
  return (
    <>
      <Field name="tax_id" label={TAX_LABEL} {...bind('tax_id')} />
      <Field name="pan" label={LABELS.pan} {...bind('pan')} />
    </>
  )
}

export function BankFields({ bind = star() }) {
  return (
    <>
      <Field name="account_holder" label={LABELS.account_holder} {...bind('account_holder')} />
      <Field name="bank_name" label={LABELS.bank_name} {...bind('bank_name')} />
      {BANK_FIELDS.map(([key, label]) => <Field key={key} name={key} label={label} {...bind(key)} />)}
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
export function buildSubmission(get) {
  const bank = { account_holder: get('account_holder'), bank_name: get('bank_name') }
  for (const [key] of BANK_FIELDS) bank[key] = get(key)
  return {
    company: {
      legal_name: get('legal_name'), trade_name: get('trade_name'), entity_type: get('entity_type'), country: 'IN',
      lei: get('lei'),
      address: { line1: get('line1'), city: get('city'), state: get('state'), postal_code: get('postal_code'), country: 'IN' },
    },
    tax: { tax_id: get('tax_id'), pan: get('pan') },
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
