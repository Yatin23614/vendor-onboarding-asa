import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, DOC_LABELS } from '../api.js'
import { useAuth } from '../auth.jsx'
import { BankFields, buildBody, buildSubmission, CompanyFields, ContactFields, FileField, TaxFields } from '../components/VendorFields.jsx'
import useTitle from '../useTitle.js'

export default function NewRun() {
  useTitle('New submission')
  const { demo } = useAuth()  // prepared sample vendors exist only in demo mode; a live site has none
  const [samples, setSamples] = useState([])
  const [busy, setBusy] = useState(null)
  const [error, setError] = useState(null)
  const navigate = useNavigate()

  useEffect(() => {
    if (!demo) { setSamples([]); return }
    api.samples().then(setSamples).catch((e) => setError(e.message))
  }, [demo])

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
        {demo ? 'Pick a prepared vendor to watch the process run, or fill in the form yourself with your own PDFs.'
          : "Fill in the vendor's details and attach their PDFs."}
      </p>
      {error && <p className="error" role="alert">{error}</p>}

      {demo && (
        <>
          <h2 className="group-title">Clean submissions</h2>
          <div className="samples">{happy.map((s) => <Sample key={s.name} s={s} busy={busy} onRun={runSample} />)}</div>

          <h2 className="group-title">Problem submissions</h2>
          <div className="samples">{edge.map((s) => <Sample key={s.name} s={s} busy={busy} onRun={runSample} />)}</div>
        </>
      )}

      <details className="own" open={!demo || undefined}>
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
    const body = buildBody(buildSubmission(v, country), (docType) => f.get(docType))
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
        Leave anything blank to see how the process handles an incomplete submission. Only PDFs are accepted. <span aria-hidden="true">*</span> marks the fields every submission needs.
      </p>
      <fieldset>
        <legend>Company</legend>
        <CompanyFields country={country} setCountry={setCountry} />
      </fieldset>
      <fieldset>
        <legend>Tax</legend>
        <TaxFields country={country} />
      </fieldset>
      <fieldset>
        <legend>Bank account for payments</legend>
        <BankFields country={country} />
      </fieldset>
      <fieldset>
        <legend>Contact and scope</legend>
        <ContactFields />
      </fieldset>
      <fieldset>
        <legend>Documents (PDF)</legend>
        {Object.entries(DOC_LABELS).map(([key, label]) => <FileField key={key} name={key} label={label} />)}
      </fieldset>
      {error && <p className="error" role="alert">{error}</p>}
      <button className="button primary" disabled={sending}>{sending ? 'Sending…' : 'Run onboarding checks'}</button>
    </form>
  )
}
