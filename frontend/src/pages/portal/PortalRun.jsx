// One submission: its status in plain words, the messages sent to the vendor and, when we need something,
// a form to send the correction.
import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, DOC_LABELS } from '../../api.js'
import { CATEGORIES, ENTITY_TYPES, Field, FileField, Select } from '../../components/VendorFields.jsx'
import DocCheck, { checkId } from '../../components/DocCheck.jsx'
import { withdrawals } from './docCheck.js'
import { buildPatch, correctionDocLabel, correctionHint, fieldsFor, slot, slotOfPath } from './patch.js'
import { PHONE_HINT } from '../../phone.js'
import { dateOf, isWorking, NEEDS_YOU_LINE, NotApprovedNext, STATUS_LINE } from '../../components/PortalStatus.jsx'
import Pet from '../../pet/Pet.jsx'
import useContact, { ContactLine } from '../../components/contact.jsx'
import useFiles from './useFiles.js'
import useTitle from '../../useTitle.js'

const POLL_MS = 5000
const RUN_INTRO = 'This page updates by itself. Ask me what a status means or what happens next.'
const awaitingOutcome = (word) => isWorking(word) || word === 'We need something from you'

export default function PortalRun() {
  const { id } = useParams()
  const [run, setRun] = useState(null)
  const [error, setError] = useState(null)
  const navigate = useNavigate()
  const contact = useContact()
  const word = run?.status_word
  useTitle('Track your request')

  // A correction replaced this submission (a link in an older message): go on to the newest one.
  const show = (r) => {
    if (r && typeof r.moved_to === 'string') { navigate(`/portal/track/${encodeURIComponent(r.moved_to)}`, { replace: true }); return false }
    setRun(r)
    return true
  }

  useEffect(() => {
    let alive = true
    setRun(null)
    setError(null)
    api.portalRun(id).then((r) => alive && show(r)).catch((e) => alive && setError(e))
    return () => { alive = false }
  }, [id])

  // While we are working on it, look again every 5 seconds. Stop when the tab is hidden or the status is final.
  useEffect(() => {
    if (!awaitingOutcome(word)) return undefined
    let alive = true
    let timer = null
    const stop = () => { clearTimeout(timer); timer = null }
    const schedule = (delay) => {
      stop()
      if (document.visibilityState !== 'visible') return
      timer = setTimeout(async () => {
        try {
          const next = await api.portalRun(id)
          if (!alive || !show(next)) return
          if (!awaitingOutcome(next.status_word)) return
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
  const asks = Array.isArray(run.asks) ? run.asks : []
  const needsYou = run.status_word === 'We need something from you'
  // With a list of asks the line points at it; the email may never have been sent (an invalid address).
  const statusLine = (r) => (needsYou && asks.length ? NEEDS_YOU_LINE : STATUS_LINE[r.status_word])

  return (
    <div className="page narrow has-pet">
      <Link className="back" to="/portal">Your submissions</Link>
      <p className="eyebrow">Company registration</p>
      <h1>Track your request</h1>
      <p className="lede">{run.vendor_name}</p>
      <p className="muted tracking-reference">Reference: {run.id}</p>
      <p className="muted">Sent {dateOf(run.created_at)}</p>
      <section className="panel status-panel" aria-labelledby="status-title">
        <h2 id="status-title" className="sr-only">Status</h2>
        <span className={`chip chip-${run.tracking?.outcome === 'Accepted' ? 'approved' : run.tracking?.outcome === 'Rejected' ? 'rejected' : 'running'}`}>{run.tracking?.outcome || run.status_word}</span>
        <p className="small muted">Updates automatically while your request is being checked.</p>
        {/* Only this sentence is a live region: it changes when the status does. */}
        <p role="status">{run.status_line || statusLine(run)}</p>
        {needsYou && asks.length > 0 && (
          <ol className="asks" aria-label="What we need from you">
            {asks.map((a, i) => <li key={i}>{a}</li>)}
          </ol>
        )}
        {run.status_word === 'Not approved' && <NotApprovedNext contact={contact} reference={run.id} />}
        {run.status_word !== 'Not approved' && <ContactLine email={contact} />}
      </section>

      {run.tracking && <section className="tracking-section" aria-labelledby="progress-title">
        <h2 id="progress-title" className="group-title">Registration progress</h2>
        <ProgressList items={run.tracking.steps} />
        <h2 className="group-title">Document verification</h2>
        <p className="muted">Each document is checked separately. Cleared items have completed their checks; the overall outcome appears above.</p>
        <ProgressList items={run.tracking.documents} />
        {!run.tracking.documents.length && <p className="muted">No documents were required for this request.</p>}
      </section>}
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

      {needsYou && <Correction id={run.id} country={run.country || 'IN'} askedFields={run.asked_fields || []}
                               askedDocuments={run.asked_documents || []} reviewRequested={run.review_requested_documents || []} />}
      <Pet step={null} intro={RUN_INTRO} payload={null} />
    </div>
  )
}

function ProgressList({ items }) {
  return <ul className="tracking-list">{items.map((item) => <li key={item.key || item.label} className="panel tracking-row">
    <span>{item.label}</span><span className={`chip chip-${item.status === 'Cleared' ? 'approved' : ['Missing', 'Needs correction'].includes(item.status) ? 'vendor' : 'running'}`}>{item.status}</span>
  </li>)}</ul>
}

const ASKED_LINE = 'We asked about this.'
const inputId = (group, key) => `f-fix_${group.replace('.', '_')}_${key}`

function Correction({ id, country, askedFields, askedDocuments, reviewRequested = [] }) {
  // Documents the vendor earlier asked a person to check. A file kept as it is keeps its request unless withdrawn.
  const [withdrawn, setWithdrawn] = useState({})
  const [values, setValues] = useState({})
  const [sending, setSending] = useState(false)
  const [error, setError] = useState(null)
  const [hints, setHints] = useState({})  // {slot: format hint}, as on the first form: hints only, the server decides
  const warned = useRef('')
  const { files, fileErrors, choose, remove, clearError, checks, reviews, askReview, undoReview, setNote, documentReviews, announcement } = useFiles({ live: true, country })
  const navigate = useNavigate()

  const alertRef = useRef(null)
  const fail = (message) => {
    setError(message)
    setTimeout(() => alertRef.current?.focus(), 0)
  }

  const asked = new Set(askedFields.map(slotOfPath))
  // The fields we asked about come first, in the form's own order; then everything else.
  const own = fieldsFor(country)
  const fields = [...own.filter(([g, k]) => asked.has(slot(g, k))), ...own.filter(([g, k]) => !asked.has(slot(g, k)))]
  const labelOfDoc = (doc) => correctionDocLabel(country, doc)
  const docs = [...askedDocuments.filter((d) => d in DOC_LABELS), ...Object.keys(DOC_LABELS).filter((d) => !askedDocuments.includes(d))]
  const pointers = [
    ...own.filter(([g, k]) => asked.has(slot(g, k))).map(([g, k, label]) => [inputId(g, k), label]),
    ...askedDocuments.filter((d) => d in DOC_LABELS).map((d) => [`f-${d}`, labelOfDoc(d)]),
  ]

  const hintFor = (group, key, value) => correctionHint(group, key, value, country)
  const problems = () => {
    const out = {}
    for (const [group, key] of own) {
      const hint = hintFor(group, key, values[slot(group, key)])
      if (hint) out[slot(group, key)] = hint
    }
    return out
  }

  async function submit(event) {
    event.preventDefault()
    const patch = buildPatch(values)
    if (Object.keys(fileErrors).length) {
      fail('One of the files cannot be sent. Choose a PDF up to 10 MB, or remove it.')
      return
    }
    if (!Object.keys(patch).length && !Object.keys(files).length) {
      fail('Add a change or a document first.')
      return
    }
    // Format hints stop the first send; a second send with the same values goes ahead (the server still decides).
    const found = problems()
    const key = JSON.stringify(values)
    if (Object.keys(found).length && warned.current !== key) {
      warned.current = key
      setHints(found)
      fail('Please check the marked fields. If they are right, choose Send the correction again.')
      return
    }
    const body = new FormData()
    const asks = { ...withdrawals(reviewRequested, withdrawn, files), ...documentReviews() }
    body.append('submission', JSON.stringify(Object.keys(asks).length ? { ...patch, document_reviews: asks } : patch))
    for (const doc of Object.keys(DOC_LABELS)) if (files[doc]) body.append(doc, files[doc])
    setSending(true)
    setError(null)
    try {
      const { run_id } = await api.portalResubmit(id, body)
      navigate(`/portal/track/${run_id}`)
    } catch (e) {
      fail(e.message)
      setSending(false)
    }
  }

  return (
    <section className="step-card correction" aria-labelledby="fix-title">
      <h2 id="fix-title">Send the correction</h2>
      <p className="lede">
        Fill in only what the list above asks you to change. Everything else stays as you sent it. If it asks for a
        new document, attach it here.
      </p>
      <form className="step-fields" noValidate onSubmit={submit}>
        {pointers.length > 0 && (
          <div className="asked-summary wide-row">
            <p id="fix-asked-title">We asked about {pointers.length === 1 ? 'this' : 'these'}. They are first in the form and marked:</p>
            <ul aria-labelledby="fix-asked-title">
              {pointers.map(([target, label]) => (
                <li key={target}>
                  <button type="button" className="link" onClick={() => document.getElementById(target)?.focus()}>{label}</button>
                </li>
              ))}
            </ul>
          </div>
        )}
        {fields.map(([group, key, label, kind]) => {
          const name = `fix_${group.replace('.', '_')}_${key}`
          const at = slot(group, key)
          const bind = {
            value: values[at] || '',
            onChange: (e) => {
              const value = e.target.value
              setValues((v) => ({ ...v, [at]: value }))
              if (hints[at] && !hintFor(group, key, value)) setHints(({ [at]: _, ...rest }) => rest)
            },
            asked: asked.has(at) ? ASKED_LINE : undefined,
          }
          if (kind === 'entity') return <Select key={name} name={name} label={label} options={ENTITY_TYPES} placeholder="Leave as it is" {...bind} />
          if (kind === 'category') return <Select key={name} name={name} label={label} options={CATEGORIES} placeholder="Leave as it is" {...bind} />
          return <Field key={name} name={name} label={label} type={kind === 'email' || kind === 'number' || kind === 'tel' ? kind : 'text'}
                        hint={kind === 'tel' ? PHONE_HINT : undefined} maxLength={kind === 'tel' ? 40 : undefined} wide={key === 'line1'}
                        error={hints[at]} onBlur={(e) => {
                          if (e.relatedTarget?.type === 'submit') return  // the send shows it; the button must not jump away
                          const hint = hintFor(group, key, e.target.value)
                          setHints(({ [at]: _, ...rest }) => (hint ? { ...rest, [at]: hint } : rest))
                        }} {...bind} />
        })}
        {docs.map((doc) => (
          <FileField key={doc} name={doc} label={labelOfDoc(doc)} error={fileErrors[doc]} chosen={files[doc]?.name}
                     asked={askedDocuments.includes(doc) ? ASKED_LINE : undefined}
                     describedBy={files[doc] && checks[doc] ? checkId(doc) : undefined}
                     onChange={(e) => choose(doc, e)} onRemove={() => { remove(doc); clearError(doc) }}>
            {files[doc] && <DocCheck doc={doc} check={checks[doc]} review={reviews[doc]} onAskReview={() => askReview(doc)}
                                     onUndo={() => undoReview(doc)} onNote={(note) => setNote(doc, note)} />}
            {!files[doc] && reviewRequested.includes(doc) && (
              <p className="doc-check doc-check-line" aria-live="polite">
                {withdrawn[doc] ? 'You withdrew your request for a person to check this document.' : 'You asked a person to check this document.'}
                <button type="button" className="link" onClick={() => setWithdrawn((w) => ({ ...w, [doc]: !w[doc] }))}>
                  {withdrawn[doc] ? 'Undo' : 'Withdraw'}<span className="sr-only"> the request for {labelOfDoc(doc).toLowerCase()}</span>
                </button>
              </p>
            )}
          </FileField>
        ))}
        <p className="sr-only" aria-live="polite" aria-atomic="true">{announcement}</p>
        {error && <p className="error wide-row" role="alert" tabIndex={-1} ref={alertRef}>{error}</p>}
        <div className="step-actions wide-row">
          <button type="submit" className="button primary" disabled={sending}>{sending ? 'Sending…' : 'Send the correction'}</button>
        </div>
      </form>
    </section>
  )
}
