import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, COUNTRIES, DOC_LABELS } from '../api.js'

const BANK_FIELDS = {
  IN: [['account_number', 'Account number'], ['ifsc', 'IFSC code']],
  US: [['account_number', 'Account number'], ['routing_number', 'ABA routing number']],
  GB: [['account_number', 'Account number'], ['sort_code', 'Sort code'], ['iban', 'IBAN (optional)']],
  DE: [['iban', 'IBAN'], ['swift', 'BIC / SWIFT']],
}
const TAX_LABEL = { IN: 'GSTIN', US: 'EIN', GB: 'UK VAT number', DE: 'USt-IdNr. (VAT ID)' }

export default function NewRun() {
  const [samples, setSamples] = useState([])
  const [busy, setBusy] = useState(null)
  const [error, setError] = useState(null)
  const navigate = useNavigate()

  useEffect(() => {
    api.samples().then(setSamples).catch((e) => setError(e.message))
  }, [])

  async function runSample(name) {
    setBusy(name)
    setError(null)
    try {
      const { run_id } = await api.runSample(name)
      navigate(`/runs/${run_id}`)
    } catch (e) {
      setError(e.message)
      setBusy(null)
    }
  }

  const happy = samples.filter((s) => s.kind === 'happy')
  const edge = samples.filter((s) => s.kind === 'edge')

  return (
    <div className="page narrow">
      <h1>New submission</h1>
      <p className="lede">
        Pick a prepared vendor to watch the process run, or fill in the form yourself with your own PDFs.
      </p>
      {error && <p className="error" role="alert">{error}</p>}

      <h2 className="group-title">Clean submissions</h2>
      <div className="samples">{happy.map((s) => <Sample key={s.name} s={s} busy={busy} onRun={runSample} />)}</div>

      <h2 className="group-title">Problem submissions</h2>
      <div className="samples">{edge.map((s) => <Sample key={s.name} s={s} busy={busy} onRun={runSample} />)}</div>

      <details className="own">
        <summary>Fill in a submission yourself</summary>
        <OwnForm onDone={(id) => navigate(`/runs/${id}`)} />
      </details>
    </div>
  )
}

function Sample({ s, busy, onRun }) {
  return (
    <article className="sample">
      <div>
        <h3>{s.title}</h3>
        <p>{s.description}</p>
        <p className="expect">Expected: {s.expected}</p>
      </div>
      <button className="button" onClick={() => onRun(s.name)} disabled={busy !== null}>
        {busy === s.name ? 'Starting…' : 'Run'}
      </button>
    </article>
  )
}

export function OwnForm({ onDone }) {
  const [country, setCountry] = useState('IN')
  const [sending, setSending] = useState(false)
  const [error, setError] = useState(null)

  async function submit(event) {
    event.preventDefault()
    const f = new FormData(event.currentTarget)
    const v = (k) => (f.get(k) || '').toString().trim() || null
    const bank = { account_holder: v('account_holder'), bank_name: v('bank_name'), bank_country: country }
    for (const [key] of BANK_FIELDS[country]) bank[key] = v(key)
    const submission = {
      company: {
        legal_name: v('legal_name'), trade_name: v('trade_name'), entity_type: v('entity_type'), country,
        address: { line1: v('line1'), city: v('city'), state: v('state'), postal_code: v('postal_code'), country },
      },
      tax: { tax_id: v('tax_id'), pan: country === 'IN' ? v('pan') : null },
      bank,
      contact: { name: v('contact_name'), email: v('email') },
      category: v('category'),
      annual_spend_usd: v('spend') ? Number(v('spend')) : null,
    }
    const body = new FormData()
    body.append('submission', JSON.stringify(submission))
    for (const docType of Object.keys(DOC_LABELS)) {
      const file = f.get(docType)
      if (file && file.size) body.append(docType, file)
    }
    setSending(true)
    setError(null)
    try {
      const { run_id } = await api.submit(body)
      onDone(run_id)
    } catch (e) {
      setError(e.message)
      setSending(false)
    }
  }

  return (
    <form className="form" onSubmit={submit}>
      <p className="muted small">
        Leave anything blank to see how the process handles an incomplete submission. Only PDFs are accepted.
      </p>
      <fieldset>
        <legend>Company</legend>
        <Field name="legal_name" label="Legal company name" />
        <Field name="trade_name" label="Trade name (if different)" />
        <label>
          <span>Type of business</span>
          <select name="entity_type" defaultValue="company">
            <option value="company">Company</option>
            <option value="llp">LLP</option>
            <option value="partnership">Partnership</option>
            <option value="sole_proprietor">Sole proprietor</option>
          </select>
        </label>
        <label>
          <span>Country of registration</span>
          <select value={country} onChange={(e) => setCountry(e.target.value)}>
            {Object.entries(COUNTRIES).map(([code, name]) => <option key={code} value={code}>{name}</option>)}
          </select>
        </label>
        <Field name="line1" label="Registered address" wide />
        <Field name="city" label="City" />
        <Field name="state" label="State / region" />
        <Field name="postal_code" label="Postal code" />
      </fieldset>
      <fieldset>
        <legend>Tax</legend>
        <Field name="tax_id" label={TAX_LABEL[country]} />
        {country === 'IN' && <Field name="pan" label="PAN" />}
      </fieldset>
      <fieldset>
        <legend>Bank account for payments</legend>
        <Field name="account_holder" label="Account holder name" />
        <Field name="bank_name" label="Bank name" />
        {BANK_FIELDS[country].map(([key, label]) => <Field key={`${country}-${key}`} name={key} label={label} />)}
      </fieldset>
      <fieldset>
        <legend>Contact and scope</legend>
        <Field name="contact_name" label="Contact person" />
        <Field name="email" label="Contact email" type="email" />
        <label>
          <span>What will you supply?</span>
          <select name="category" defaultValue="">
            <option value="">Choose…</option>
            <option value="software">Software</option>
            <option value="professional_services">Professional services</option>
            <option value="goods">Goods</option>
            <option value="logistics">Logistics</option>
            <option value="facilities">Facilities (on-site work)</option>
          </select>
        </label>
        <Field name="spend" label="Expected spend per year (USD)" type="number" />
      </fieldset>
      <fieldset>
        <legend>Documents (PDF)</legend>
        {Object.entries(DOC_LABELS).map(([key, label]) => (
          <label key={key} className="wide">
            <span>{label}</span>
            <input type="file" name={key} accept="application/pdf" />
          </label>
        ))}
      </fieldset>
      {error && <p className="error" role="alert">{error}</p>}
      <button className="button primary" disabled={sending}>{sending ? 'Sending…' : 'Run onboarding checks'}</button>
    </form>
  )
}

function Field({ name, label, type = 'text', wide }) {
  return (
    <label className={wide ? 'wide' : undefined}>
      <span>{label}</span>
      <input name={name} type={type} autoComplete="off" />
    </label>
  )
}
