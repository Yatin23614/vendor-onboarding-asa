// The form fields a vendor's details are typed into. The staff "fill in a submission" form and the vendor portal
// both use these, so the labels, the per-country fields and the submission shape live in one place.
// The vendor chooses the country of registration first (ADR-0011); the tax, bank and company-number fields then
// come from the country table (countries.js, written from backend/app/countries.py).
import { useEffect, useMemo, useRef, useState } from 'react'
import { DOC_LABELS } from '../api.js'
import { accountLengthHint } from '../formats.js'
import { bankFields, companyFields, COUNTRY_OPTIONS, docLabel, taxFields, taxLabel } from '../countries.js'
import { LABELS } from './vendorShape.js'
import { ifscLookup, ifscMessage } from './ifscLookup.js'
import { PHONE_HINT } from '../phone.js'

export { taxLabel }
export { buildSubmission, LABELS, labelOf } from './vendorShape.js'
export const ENTITY_TYPES = [['company', 'Company'], ['llp', 'LLP'], ['partnership', 'Partnership'], ['sole_proprietor', 'Sole proprietor']]
export const CATEGORIES = [
  ['software', 'Software'], ['professional_services', 'Professional services'], ['goods', 'Goods'],
  ['logistics', 'Logistics'], ['facilities', 'Facilities (on-site work)'],
]


const none = {}

// The fields every submission needs (they get a * and aria-required). It mirrors checks.required_fields
// and the portal's steps.js; the staff form uses it too, so both forms mark the same fields. A country's own field
// is required as the country table says (a UK account number is starred even though an IBAN can stand in for it).
const OPTIONAL = new Set(['trade_name', 'state', 'lei', 'spend', 'bank_name'])
export function isRequired(key, country) {
  const own = [...companyFields(country), ...taxFields(country), ...bankFields(country)].find((f) => f.key === key)
  return own ? own.required : !OPTIONAL.has(key)
}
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

export function Field({ name, label, type = 'text', wide, error, required, hint, asked, describedBy, ...rest }) {
  const id = `f-${name}`
  const open = asked && !(rest.value ?? '').toString().trim()
  return (
    <div className={classes(wide, asked, error)}>
      <label>
        <span>{label}<Req show={required} /></span>
        <input id={id} name={name} type={type} autoComplete="off" aria-required={required || undefined}
               aria-invalid={error || open ? true : undefined}
               aria-describedby={ids(asked && `${id}-asked`, error ? `${id}-error` : hint && `${id}-hint`, describedBy)}
               inputMode={type === 'number' ? 'decimal' : undefined} {...rest} />
      </label>
      <AskedLine id={id} asked={asked} />
      {hint && !error && <p className="field-hint" id={`${id}-hint`}>{hint}</p>}
      {error && <p className="field-error" id={`${id}-error`}>{error}</p>}
    </div>
  )
}

export function Select({ name, label, options, placeholder, wide, error, required, asked, hint, ...rest }) {
  const id = `f-${name}`
  const open = asked && !rest.value
  return (
    <div className={classes(wide, asked, error)}>
      <label>
        <span>{label}<Req show={required} /></span>
        <select id={id} name={name} aria-required={required || undefined} aria-invalid={error || open ? true : undefined}
                aria-describedby={ids(asked && `${id}-asked`, error ? `${id}-error` : hint && `${id}-hint`)} {...rest}>
          {placeholder && <option value="">{placeholder}</option>}
          {options.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
        </select>
      </label>
      <AskedLine id={id} asked={asked} />
      {hint && !error && <p className="field-hint" id={`${id}-hint`}>{hint}</p>}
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

// The hint under the legal name: the name as on the country's tax certificate.
export const legalNameHint = (country) =>
  (country ? `The name exactly as on your ${docLabel(country, 'tax_certificate')}.` : 'Your full registered name.')

// The country of registration, always first. `onCountry(code)` is called with the new code (the portal resets the
// fields that differ by country); the staff form passes `country` and `onCountry` too, so its fields follow.
export function CountrySelect({ country, onCountry, error, onBlur }) {
  return (
    <Select name="country" label={LABELS.country} options={COUNTRY_OPTIONS} placeholder="Choose the country…" required wide
            value={country || ''} error={error} onBlur={onBlur} onChange={(e) => onCountry(e.target.value)}
            hint="Where your company is registered. The tax ID, bank details and documents we ask for depend on it." />
  )
}

// `bind(key)` gives {value, onChange, error, required} for a key (the portal); the staff form passes nothing.
export function CompanyFields({ country, bind = star(country) }) {
  return (
    <>
      <Field name="legal_name" label={LABELS.legal_name} hint={legalNameHint(country)} {...bind('legal_name')} />
      <Field name="trade_name" label={LABELS.trade_name} {...bind('trade_name')} />
      <Select name="entity_type" label={LABELS.entity_type} options={ENTITY_TYPES} required
              {...(bind('entity_type').value === undefined ? { defaultValue: 'company' } : bind('entity_type'))} />
      {companyFields(country).map((f) => (
        <Field key={`${country}-${f.key}`} name={f.key} label={f.label} hint={f.hint} {...bind(f.key)} />
      ))}
      <Field name="line1" label={LABELS.line1} wide {...bind('line1')} />
      <Field name="city" label={LABELS.city} {...bind('city')} />
      <Field name="state" label={LABELS.state} {...bind('state')} />
      <Field name="postal_code" label={LABELS.postal_code} {...bind('postal_code')} />
      <Field name="lei" label={LABELS.lei} {...bind('lei')}
             hint="Legal Entity Identifier: 20 letters and numbers. Leave it empty if you don't have one." />
    </>
  )
}

export function TaxFields({ country, bind = star(country) }) {
  return (
    <>
      {taxFields(country).map((f) => (
        <Field key={`${country}-${f.key}`} name={f.key} label={f.label} hint={f.hint} {...bind(f.key)} />
      ))}
    </>
  )
}

// `lookupIfsc(code, signal)` (optional): the server's IFSC auto-fill. With it, a well-formed IFSC fills the bank
// name, shown read-only with the branch; when the bank can't be found or checked, the vendor may type it (it stays
// optional). The portal's forms are controlled (`bind` gives value and onChange); the staff form is not, so here
// the IFSC and account number are followed as they are typed, and an auto-filled bank name is a read-only input
// named bank_name that FormData picks up.
export function BankFields({ country, bind = star(country), lookupIfsc }) {
  if (country !== 'IN') {
    return (
      <>
        <Field name="account_holder" label={LABELS.account_holder} {...bind('account_holder')} />
        <Field name="bank_name" label={LABELS.bank_name} {...bind('bank_name')} />
        {bankFields(country).map((f) => (
          <Field key={`${country}-${f.key}`} name={f.key} label={f.label} hint={f.hint} {...bind(f.key)} />
        ))}
      </>
    )
  }
  return <IndianBankFields bind={bind} lookupIfsc={lookupIfsc} />
}

// India: the IFSC fills the bank name (GET /api/portal/ifsc/{code}), and the account number is 9 to 18 digits.
function IndianBankFields({ bind, lookupIfsc }) {
  const controlled = bind('ifsc').value !== undefined
  const [typed, setTyped] = useState({ ifsc: '', account_number: '' })
  const ifsc = controlled ? bind('ifsc').value : typed.ifsc
  const account = controlled ? bind('account_number').value : typed.account_number
  const [found, setFound] = useState(null)   // the latest final answer, for the code in the box
  const lookup = useMemo(() => (lookupIfsc ? ifscLookup(lookupIfsc) : null), [lookupIfsc])
  useEffect(() => () => lookup?.stop(), [lookup])
  useEffect(() => {
    lookup?.update(ifsc, (result) => { if (result.status !== 'checking') setFound(result.status === 'idle' ? null : result) })
  }, [lookup, ifsc])

  // Fill the bank name from the IFSC; clear it again only if we filled it and the code changed.
  const filled = useRef(null)
  const nameBind = bind('bank_name')
  const setName = controlled ? nameBind.onChange : null
  const bank = found?.status === 'found' ? found.bank : null
  useEffect(() => {
    if (!setName) return
    if (bank) { filled.current = bank; if (nameBind.value !== bank) setName({ target: { value: bank } }) }
    if (!bank && filled.current && nameBind.value === filled.current) { filled.current = null; setName({ target: { value: '' } }) }
  }, [bank]) // eslint-disable-line react-hooks/exhaustive-deps

  const follow = (key) => (controlled ? {} : { onInput: (e) => setTyped((t) => ({ ...t, [key]: e.target.value })) })
  const lengthHint = accountLengthHint(ifsc, account)
  const branch = found?.status === 'found' ? [found.branch, found.city].filter(Boolean).join(', ') : null
  return (
    <>
      <Field name="account_holder" label={LABELS.account_holder} {...bind('account_holder')} />
      <Field name="ifsc" label={LABELS.ifsc} {...bind('ifsc')} {...follow('ifsc')}
             describedBy={lookup ? 'ifsc-status' : undefined} />
      {lookup && <p className="field-hint ifsc-status wide-row" id="ifsc-status" aria-live="polite">{ifscMessage(found)}</p>}
      {bank
        ? <Field key="bank-auto" name="bank_name" label={`${LABELS.bank_name} (from the IFSC code)`} value={bank} readOnly
                 hint={branch ? `Branch: ${branch}` : undefined} />
        : <Field key="bank-typed" name="bank_name" label={LABELS.bank_name} {...nameBind}
                 hint={found ? 'You can type the bank name, or leave it empty.' : undefined} />}
      <Field name="account_number" label={LABELS.account_number} {...bind('account_number')} {...follow('account_number')}
             hint={lengthHint || '9 to 18 digits.'} />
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
