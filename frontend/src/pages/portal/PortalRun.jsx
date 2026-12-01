// One submission: its status in plain words, the messages sent to the vendor and, when we need something,
// a form to send the correction.
import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, DOC_LABELS } from '../../api.js'
import { Field, FileField, LABELS } from '../../components/VendorFields.jsx'
import PortalChip, { dateOf, isWorking, STATUS_LINE } from '../../components/PortalStatus.jsx'
import useFiles from './useFiles.js'

const POLL_MS = 5000

export default function PortalRun() {
  const { id } = useParams()
  const [run, setRun] = useState(null)
  const [error, setError] = useState(null)
  const word = run?.status_word

  useEffect(() => {
    let alive = true
    setRun(null)
    setError(null)
    api.portalRun(id).then((r) => alive && setRun(r)).catch((e) => alive && setError(e))
    return () => { alive = false }
  }, [id])

  // While we are working on it, look again every 5 seconds. Stop when the tab is hidden or the status is final.
  useEffect(() => {
    if (!isWorking(word)) return undefined
    let alive = true
    let timer = null
    const stop = () => { clearTimeout(timer); timer = null }
    const schedule = (delay) => {
      stop()
      if (document.visibilityState !== 'visible') return
      timer = setTimeout(async () => {
        try {
          const next = await api.portalRun(id)
          if (!alive) return
          setRun(next)
          if (!isWorking(next.status_word)) return
        } catch { /* try again on the next tick */ }
        if (alive) schedule(POLL_MS)
      }, delay)
    }
    const onVisibility = () => (document.visibilityState === 'visible' ? schedule(0) : stop())
    document.addEventListener('visibilitychange', onVisibility)
    schedule(POLL_MS)
    return () => { alive = false; stop(); document.removeEventListener('visibilitychange', onVisibility) }
  }, [id, word])

  if (error) {
    return (
      <div className="page narrow">
        <section className="panel notice">
          <h1>{error.status === 404 ? "We couldn't find that submission." : "We couldn't open that submission."}</h1>
          {error.status !== 404 && <p className="lede">{error.message}</p>}
          <Link className="button" to="/portal">Back to your submissions</Link>
        </section>
      </div>
    )
  }
  if (!run) return <p className="empty" role="status">Loading…</p>

  return (
    <div className="page narrow">
      <Link className="back" to="/portal">Your submissions</Link>
      <h1>{run.vendor_name}</h1>
      <p className="muted">Sent {dateOf(run.created_at)}</p>
      <section className="panel status-panel" aria-live="polite">
        <PortalChip word={run.status_word} />
        <p>{STATUS_LINE[run.status_word]}</p>
      </section>

      <h2 className="group-title">Messages</h2>
      {run.messages.length === 0 && <p className="muted">No messages yet.</p>}
      <div className="messages">
        {[...run.messages].reverse().map((m, i) => (
          <article key={`${m.at}-${i}`} className="panel message">
            <h3>{m.subject}</h3>
            <p className="muted small">{dateOf(m.at)}</p>
            <p className="msg-body">{m.body}</p>
          </article>
        ))}
      </div>

      {run.status_word === 'We need something from you' && <Correction id={run.id} />}
    </div>
  )
}

const PATCH_KEYS = [
  ['tax', 'tax_id', 'Tax ID'], ['tax', 'pan', LABELS.pan],
  ['bank', 'account_holder', LABELS.account_holder], ['bank', 'bank_name', LABELS.bank_name],
  ['bank', 'account_number', LABELS.account_number], ['bank', 'iban', LABELS.iban], ['bank', 'sort_code', LABELS.sort_code],
  ['bank', 'routing_number', LABELS.routing_number], ['bank', 'ifsc', LABELS.ifsc], ['bank', 'swift', LABELS.swift],
  ['contact', 'name', LABELS.contact_name], ['contact', 'email', LABELS.email],
]

function Correction({ id }) {
  const [values, setValues] = useState({})
  const [sending, setSending] = useState(false)
  const [error, setError] = useState(null)
  const { files, fileErrors, choose, remove, clearError } = useFiles()
  const navigate = useNavigate()

  async function submit(event) {
    event.preventDefault()
    const patch = {}
    for (const [group, key] of PATCH_KEYS) {
      const value = (values[`${group}.${key}`] || '').trim()
      if (value) patch[group] = { ...patch[group], [key]: value }
    }
    if (!Object.keys(patch).length && !Object.keys(files).length) {
      setError('Add a change or a document first.')
      return
    }
    if (Object.keys(fileErrors).length) return
    const body = new FormData()
    body.append('submission', JSON.stringify(patch))
    for (const doc of Object.keys(DOC_LABELS)) if (files[doc]) body.append(doc, files[doc])
    setSending(true)
    setError(null)
    try {
      const { run_id } = await api.portalResubmit(id, body)
      navigate(`/portal/runs/${run_id}`)
    } catch (e) {
      setError(e.message)
      setSending(false)
    }
  }

  return (
    <section className="step-card correction" aria-labelledby="fix-title">
      <h2 id="fix-title">Send the correction</h2>
      <p className="lede">
        Fill in only what you want to change. Everything else stays as you sent it. If the message above asks for a
        new document, attach it here.
      </p>
      <form className="step-fields" noValidate onSubmit={submit}>
        {PATCH_KEYS.map(([group, key, label]) => (
          <Field key={`${group}.${key}`} name={`fix_${group}_${key}`} label={label}
                 type={key === 'email' ? 'email' : 'text'}
                 value={values[`${group}.${key}`] || ''}
                 onChange={(e) => setValues((v) => ({ ...v, [`${group}.${key}`]: e.target.value }))} />
        ))}
        {Object.entries(DOC_LABELS).map(([doc, label]) => (
          <FileField key={doc} name={doc} label={label} error={fileErrors[doc]} chosen={files[doc]?.name}
                     onChange={(e) => choose(doc, e)} onRemove={() => { remove(doc); clearError(doc) }} />
        ))}
        {error && <p className="error wide-row" role="alert">{error}</p>}
        <div className="step-actions wide-row">
          <button type="submit" className="button primary" disabled={sending}>{sending ? 'Sending…' : 'Send the correction'}</button>
        </div>
      </form>
    </section>
  )
}
