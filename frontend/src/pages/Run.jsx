import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, COUNTRIES, DOC_LABELS, when } from '../api.js'
import StatusChip from '../components/StatusChip.jsx'

const STAMP = {
  approved: { text: 'Approved', tone: 'approved' },
  vendor_action: { text: 'Action needed', tone: 'vendor' },
  internal_review: { text: 'In review', tone: 'review' },
  rejected: { text: 'Rejected', tone: 'rejected' },
}
const METHOD = {
  local_text: 'Read locally from the text layer',
  llm_text: 'Read by the LLM',
  llm_vision: 'Read from the scan by the LLM',
  rules_fallback: 'Read by the label reader (LLM unavailable)',
  ocr_tesseract: 'Read from the scan by Tesseract OCR',
  ocr_rapidocr: 'Read from the scan by RapidOCR',
  none: 'Could not be read',
}

function ReaderNote({ d }) {
  if (d.reader === 'local' && d.confirmed_by?.length) {
    return (
      <p className="reader reader-local">
        <b>No LLM needed.</b> Backed up by: {d.confirmed_by.join(', ')}.
      </p>
    )
  }
  if (d.escalated_because?.length) {
    return (
      <p className="reader reader-llm">
        <b>{d.reader === 'llm' ? 'Asked the LLM' : 'Could not confirm locally'}</b> because {d.escalated_because.join('; ')}.
      </p>
    )
  }
  return null
}
const PERCENT = (n) => `${Math.round(n * 100)}%`

export default function Run() {
  const { id } = useParams()
  const [run, setRun] = useState(null)
  const [error, setError] = useState(null)
  const [picked, setPicked] = useState(null)
  const [lightAt, setLightAt] = useState(0)
  const spineRef = useRef(null)

  const load = useCallback(() => api.run(id).then(setRun).catch((e) => setError(e.message)), [id])

  useEffect(() => {
    setRun(null)
    setPicked(null)
    load()
  }, [id, load])

  const running = run?.status === 'running'
  useEffect(() => {
    if (!running) return
    const source = new EventSource(`/api/runs/${id}/events`)
    let pending = false
    source.onmessage = (message) => {
      const event = JSON.parse(message.data)
      if (event.stage === 'complete' || event.stage === 'error') source.close()
      if (!pending) {
        pending = true
        load().finally(() => (pending = false))
      }
    }
    source.onerror = () => {
      source.close()
      setTimeout(load, 500)
    }
    return () => source.close()
  }, [id, running, load])

  // The rail's light sits behind the stage being worked on (or the last one done).
  useLayoutEffect(() => {
    if (!run || !spineRef.current) return
    const list = stageStates(run)
    const current = list.find((s) => s.state === 'running') || [...list].reverse().find((s) => s.state === 'done')
    const row = current && spineRef.current.querySelector(`[data-stage="${current.id}"]`)
    if (row) setLightAt(row.offsetTop)
  }, [run])

  if (error) return <p className="empty">Couldn't load this run: {error}</p>
  if (!run) return <p className="empty">Loading…</p>

  const stages = stageStates(run)
  const active = stages.find((s) => s.state === 'running') || [...stages].reverse().find((s) => s.state === 'done')
  const selected = stages.find((s) => s.id === picked) || active || stages[0]
  const decision = run.result?.decision
  const errorEvent = run.events.find((e) => e.stage === 'error')
  const company = run.submission.company || {}

  return (
    <div className="page">
      <Link to="/" className="back">Back to dashboard</Link>
      <header className="run-head">
        <div>
          <h1>{company.legal_name || 'Unnamed vendor'}</h1>
          <p className="muted">
            {[COUNTRIES[company.country], company.trade_name && company.trade_name !== company.legal_name && `trading as ${company.trade_name}`,
              `run ${run.id}`, `started ${when(run.created_at)}`].filter(Boolean).join(', ')}
          </p>
        </div>
        <StatusChip status={run.status} pendingKind={run.pending_kind} />
      </header>

      {run.history.length > 1 && <Attempts history={run.history} current={run.id} />}
      {run.superseded_by && (
        <p className="banner">
          The vendor sent corrections after this attempt. <Link to={`/runs/${run.superseded_by}`}>See the latest attempt</Link>
        </p>
      )}

      {decision ? (
        <Verdict run={run} decision={decision} onChange={load} />
      ) : errorEvent ? (
        <p className="error">The process stopped with an error: {errorEvent.summary}</p>
      ) : (
        <div className="progress glass" aria-live="polite">
          <span className="pulse" />
          {active ? `Step ${active.index + 1} of ${stages.length}: ${active.label}` : 'Starting…'}
        </div>
      )}

      <div className="run-grid">
        <div className={`rail glass${decision || errorEvent ? ' finished' : ''}`}>
        <span className="rail-light" aria-hidden="true" style={{ '--at': lightAt }} />
        <ol className="spine" aria-label="Process stages" ref={spineRef}>
          {stages.map((s) => (
            <li key={s.id} data-stage={s.id} className={`stage st-${s.state} tone-${s.tone}${s.id === selected.id ? ' picked' : ''}`}>
              <button onClick={() => setPicked(s.id)} disabled={s.state === 'waiting'} aria-current={s.id === selected.id}>
                <span className="marker" aria-hidden="true">{s.state === 'done' ? mark(s.tone) : s.index + 1}</span>
                <span className="stage-text">
                  <span className="stage-label">{s.label}</span>
                  {s.summary && <span className="stage-summary">{s.summary}</span>}
                  {s.state === 'running' && <span className="stage-summary">Working…</span>}
                </span>
              </button>
            </li>
          ))}
        </ol>
        </div>
        <section className="detail" aria-live="polite">
          <StageDetail stage={selected} run={run} />
        </section>
      </div>

      <details className="audit">
        <summary>Audit trail ({run.audit.length} {run.audit.length === 1 ? 'entry' : 'entries'})</summary>
        <ol>
          {run.audit.map((a) => (
            <li key={a.id}>
              <time>{new Date(a.at).toLocaleString()}</time>
              <b>{a.action.replaceAll('_', ' ')}</b>
              <span className="muted">by {a.actor}</span>
              <span className="audit-detail">{auditDetail(a.detail)}</span>
            </li>
          ))}
        </ol>
      </details>
    </div>
  )
}

function stageStates(run) {
  return run.stages.map((stage, index) => {
    const started = run.events.some((e) => e.stage === stage.id && e.state === 'started')
    const done = run.events.find((e) => e.stage === stage.id && e.state === 'done')
    let tone = 'ok'
    const checks = done?.data?.checks || []
    if (stage.id === 'decision' && done?.data) {
      const d = done.data
      tone = d.status === 'approved' ? 'ok' : d.status === 'rejected' ? 'rejected' : d.pending_kind === 'internal_review' ? 'review' : 'vendor'
    } else if (checks.some((c) => c.result === 'failed' && c.severity === 'blocker')) tone = 'rejected'
    else if (checks.some((c) => c.result === 'failed')) tone = 'vendor'
    else if (checks.some((c) => c.result === 'review')) tone = 'review'
    return { ...stage, index, state: done ? 'done' : started ? 'running' : 'waiting', tone, summary: done?.summary, data: done?.data }
  })
}

function mark(tone) {
  return { ok: '✓', vendor: '!', review: '?', rejected: '✕' }[tone]
}

function StageDetail({ stage, run }) {
  if (stage.state === 'waiting') return <p className="muted">Not started yet.</p>
  if (stage.state === 'running') return <p className="muted">{stage.label}…</p>
  const data = stage.data || {}

  if (stage.id === 'intake') {
    const sub = run.submission
    return (
      <>
        <h2>{stage.label}</h2>
        <dl className="facts">
          <Fact k="Legal name" v={sub.company?.legal_name} />
          <Fact k="Business type" v={sub.company?.entity_type?.replaceAll('_', ' ')} />
          <Fact k="Tax ID" v={sub.tax?.tax_id} />
          {sub.tax?.pan && <Fact k="PAN" v={sub.tax.pan} />}
          <Fact k="Account holder" v={sub.bank?.account_holder} />
          <Fact k="Bank account" v={sub.bank?.iban || [sub.bank?.ifsc || sub.bank?.routing_number || sub.bank?.sort_code, sub.bank?.account_number].filter(Boolean).join(' / ')} />
          <Fact k="Contact" v={[sub.contact?.name, sub.contact?.email].filter(Boolean).join(', ')} />
          <Fact k="Supplies" v={sub.category?.replaceAll('_', ' ')} />
          <Fact k="Spend per year" v={sub.annual_spend_usd ? `$${sub.annual_spend_usd.toLocaleString()}` : null} />
        </dl>
        <h3>Documents received</h3>
        {data.documents?.length ? (
          <ul className="plain">{data.documents.map((d) => <li key={d.type}>{d.label}: {d.filename}</li>)}</ul>
        ) : <p className="muted">None.</p>}
      </>
    )
  }

  if (stage.id === 'decision') {
    return (
      <>
        <h2>{stage.label}</h2>
        <p>{stage.summary}</p>
        <h3>How the decision is made</h3>
        <ol className="rules">
          <li>Any hard stop (fraud signal, inactive tax registration, sanctions, duplicate) means <b>rejected</b>.</li>
          <li>Otherwise, anything the vendor can fix means <b>waiting on vendor</b>, with a list of what to send.</li>
          <li>Otherwise, anything a person must judge means <b>waiting on review</b>.</li>
          <li>Otherwise <b>approved</b>, and the vendor is added to the vendor master.</li>
        </ol>
        <p className="muted small">
          The LLM only reads documents. These rules make the decision, so the same submission always gets the same answer.
        </p>
      </>
    )
  }

  if (stage.id === 'notify') {
    return (
      <>
        <h2>{stage.label}</h2>
        <p>{stage.summary}</p>
        {data.subject && <Email message={data} />}
      </>
    )
  }

  return (
    <>
      <h2>{stage.label}</h2>
      <p className="muted">{stage.summary}</p>
      {data.extractions && <Extractions items={data.extractions} />}
      {stage.id === 'risk' && <RiskPanel risk={data.risk} />}
      <CheckList checks={data.checks || []} />
    </>
  )
}

function Fact({ k, v }) {
  return (
    <>
      <dt>{k}</dt>
      <dd>{v || <span className="missing">Not given</span>}</dd>
    </>
  )
}

function Extractions({ items }) {
  if (!items.length) return <p className="muted">No documents to read.</p>
  return (
    <div className="docs">
      {items.map((d) => (
        <article key={d.type} className="doc">
          <header>
            <h3>{d.label}</h3>
            <a href={`/api/documents/${d.document_id}`} target="_blank" rel="noreferrer">{d.filename}</a>
          </header>
          <p className={`method m-${d.method}`}>
            {METHOD[d.method] || d.method}
            {d.detected_type !== d.type && d.readable && (
              <b> It is actually {DOC_LABELS[d.detected_type]?.toLowerCase() || `a${d.detected_type === 'invoice' ? 'n' : ''} ${d.detected_type}`}.</b>
            )}
          </p>
          {Object.keys(d.fields).length > 0 && (
            <dl className="facts compact">
              {Object.entries(d.fields).map(([k, v]) => <Fact key={k} k={k.replaceAll('_', ' ')} v={v} />)}
            </dl>
          )}
          {d.discarded_fields && (
            <div className="discarded">
              <p className="small"><b>Set aside, not used:</b> what the reader claimed to see in this unreadable image</p>
              <dl className="facts compact">
                {Object.entries(d.discarded_fields).map(([k, v]) => <Fact key={k} k={k.replaceAll('_', ' ')} v={v} />)}
              </dl>
            </div>
          )}
          <ReaderNote d={d} />
          {d.notes && !d.confirmed_by?.length && !d.escalated_because?.length && <p className="muted small">{d.notes}</p>}
          {d.scan && <ScanFacts scan={d.scan} />}
        </article>
      ))}
    </div>
  )
}

function ScanFacts({ scan }) {
  const chance = scan.unreadable_chance
  return (
    <div className="scan-facts">
      <p className="scan-title">Scanned page, checked as an image</p>
      {chance != null && (
        <Meter label="Chance it is unreadable" value={chance} bad={chance >= 0.8}
               note={scan.problems?.length ? scan.problems.join(', ') : 'looks clear'} />
      )}
      {scan.ela_score != null && scan.forgery_status !== 'off' && (
        <p className="small">
          Signs of editing:{' '}
          <b className={scan.edited ? 'bad' : 'good'}>{scan.edited ? 'a pasted-in area stands out' : 'none found'}</b>
          <span className="muted"> (score {scan.ela_score.toFixed(2)}{scan.forgery_status === 'shadow' && ', model in shadow'})</span>
        </p>
      )}
      {scan.ela_map && (
        <figure className="ela">
          <img src={`/api/ela/${scan.ela_map}`} alt="The scan with the areas that look pasted in outlined in red" />
          <figcaption className="muted small">Outlined in red: parts of the image that were compressed differently from the rest of the page.</figcaption>
        </figure>
      )}
    </div>
  )
}

function Meter({ label, value, bad, note }) {
  return (
    <div className="meter">
      <div className="meter-head small"><span>{label}</span><b className={bad ? 'bad' : 'good'}>{PERCENT(value)}</b></div>
      <div className="meter-track"><span className={bad ? 'meter-fill bad-bg' : 'meter-fill'} style={{ width: PERCENT(value) }} /></div>
      {note && <p className="muted small">{note}</p>}
    </div>
  )
}

function RiskPanel({ risk }) {
  if (!risk) return null
  return (
    <div className={`risk risk-${risk.band}`}>
      <div className="risk-head">
        <h3>Risk score</h3>
        <span className={`band band-${risk.band}`}>{risk.band} risk</span>
      </div>
      <p>
        <b>{PERCENT(risk.chance)}</b> chance a reviewer finds a real problem with this vendor, against{' '}
        {PERCENT(risk.base_rate)} for an average vendor.
      </p>
      {risk.reasons.length > 0 ? (
        <ul>{risk.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
      ) : <p className="muted small">Nothing about this vendor raises the score much.</p>}
      <p className="muted small">
        From the {risk.model === 'lightgbm' ? 'LightGBM' : 'logistic regression'} model{risk.fallback ? ' (fallback)' : ''},
        trained on past onboardings. It orders the review queue; it never changes the decision.
      </p>
    </div>
  )
}

const RESULT_ORDER = { failed: 0, review: 1, warning: 2, passed: 3, skipped: 4 }

function CheckList({ checks }) {
  if (!checks.length) return null
  const sorted = [...checks].sort((a, b) => RESULT_ORDER[a.result] - RESULT_ORDER[b.result])
  return (
    <ul className="checks">
      {sorted.map((c) => {
        const tone = c.result === 'failed' ? (c.severity === 'blocker' ? 'rejected' : 'vendor') : c.result
        return (
          <li key={c.id} className={`check r-${tone}`}>
            <span className="check-icon" aria-hidden="true">
              {{ passed: '✓', rejected: '✕', vendor: '!', review: '?', warning: '!', skipped: '–' }[tone]}
            </span>
            <div>
              <p className="check-title">
                {c.title}
                <span className="check-result">{resultText(c)}</span>
              </p>
              {c.reason && <p className="check-reason">{c.reason}</p>}
              {c.request && <p className="check-request">We ask the vendor: {c.request}</p>}
            </div>
          </li>
        )
      })}
    </ul>
  )
}

function resultText(c) {
  if (c.result === 'failed') return c.severity === 'blocker' ? 'Hard stop' : 'Vendor must fix'
  return { passed: 'Passed', review: 'Needs a person', warning: 'Note', skipped: 'Skipped' }[c.result]
}

function Verdict({ run, decision, onChange }) {
  const key = decision.status === 'pending' ? decision.pending_kind : decision.status
  const stamp = STAMP[key]
  const message = run.result.message
  return (
    <section className={`verdict tone-${stamp.tone}`}>
      <div className="verdict-main">
        <div className="stamp" role="img" aria-label={stamp.text}>{stamp.text}</div>
        <div className="verdict-text">
          {/* The stamp is the visual heading; this one is for screen readers, so the lists below
              ("Asked from the vendor", ...) sit under a heading instead of skipping a level. */}
          <h2 className="sr-only">Decision: {stamp.text}</h2>
          <p className="headline">{decision.headline}</p>
          {decision.vendor_id && <p>Vendor ID <b className="mono-num">{decision.vendor_id}</b> created in the vendor master.</p>}
          {run.result.review && (
            <p className="muted">Decided by {run.result.review.reviewer}: "{run.result.review.note}"</p>
          )}
          <Reasons title="Hard stops" items={decision.blockers.map((b) => b.reason)} />
          <Reasons title="Asked from the vendor" items={decision.requests} />
          <Reasons title="For the reviewer to check" items={decision.review_items.map((r) => r.reason)} />
          <Reasons title="Notes" items={decision.warnings.map((w) => w.reason)} />
          {run.follow_up && !run.superseded_by && (
            <p className={run.follow_up.overdue ? 'follow overdue' : 'follow'}>
              {run.follow_up.overdue ? 'Overdue: ' : ''}
              {run.pending_kind === 'internal_review' ? 'Review due by' : 'Chase the vendor on'}{' '}
              {new Date(run.follow_up.due).toLocaleDateString([], { day: 'numeric', month: 'short' })}
              <span className="muted"> ({run.follow_up.days} days: 9 in 10 {run.pending_kind === 'internal_review' ? 'reviews finish' : 'vendors reply'} within that)</span>
            </p>
          )}
          <p className="muted small">
            {decision.counts.passed} checks passed.{run.result.risk && ` Risk score ${PERCENT(run.result.risk.chance)} (${run.result.risk.band}).`} Took {(run.result.duration_ms / 1000).toFixed(1)} seconds.
          </p>
        </div>
      </div>
      {message && (
        <details className="verdict-email">
          <summary>Email sent to the vendor</summary>
          <Email message={message} />
        </details>
      )}
      {!run.superseded_by && run.status === 'pending' && run.pending_kind === 'vendor_action' && (
        <VendorFix run={run} />
      )}
      {run.status === 'pending' && run.pending_kind === 'internal_review' && <ReviewForm run={run} onDone={onChange} />}
    </section>
  )
}

function Reasons({ title, items }) {
  if (!items?.length) return null
  return (
    <div className="reasons">
      <h3>{title}</h3>
      <ul>{items.map((t, i) => <li key={i}>{t}</li>)}</ul>
    </div>
  )
}

function Email({ message }) {
  return (
    <div className="email">
      <p><span className="muted">To</span> {message.to}</p>
      <p><span className="muted">Subject</span> {message.subject}</p>
      <pre>{message.body}</pre>
    </div>
  )
}

function VendorFix({ run }) {
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const isSample = (run.source || '').startsWith('sample:') || run.parent_id

  async function go(promise) {
    setBusy(true)
    setError(null)
    try {
      const { run_id } = await promise
      navigate(`/runs/${run_id}`)
    } catch (e) {
      setError(e.message)
      setBusy(false)
    }
  }

  function upload(event) {
    event.preventDefault()
    const f = new FormData(event.currentTarget)
    const v = (k) => (f.get(k) || '').toString().trim()
    const patch = {}
    if (v('tax_id')) patch.tax = { tax_id: v('tax_id') }
    const bank = {}
    for (const k of ['account_holder', 'account_number', 'iban']) if (v(k)) bank[k] = v(k)
    if (Object.keys(bank).length) patch.bank = bank
    const body = new FormData()
    body.append('submission', JSON.stringify(patch))
    for (const docType of Object.keys(DOC_LABELS)) {
      const file = f.get(docType)
      if (file && file.size) body.append(docType, file)
    }
    go(api.resubmit(run.id, body))
  }

  return (
    <div className="actions">
      {isSample && (
        <button className="button primary" disabled={busy} onClick={() => go(api.resubmitSample(run.id))}>
          {busy ? 'Sending…' : "Send the vendor's corrections"}
        </button>
      )}
      <button className="button" onClick={() => setOpen(!open)}>{open ? 'Close' : 'Upload corrections yourself'}</button>
      {error && <p className="error" role="alert">{error}</p>}
      {open && (
        <form className="form compact-form" onSubmit={upload}>
          <p className="muted small">Only fill in what changed. Everything else carries over from this attempt.</p>
          <label><span>Corrected tax ID</span><input name="tax_id" /></label>
          <label><span>Account holder</span><input name="account_holder" /></label>
          <label><span>Account number</span><input name="account_number" /></label>
          <label><span>IBAN</span><input name="iban" /></label>
          {Object.entries(DOC_LABELS).map(([k, label]) => (
            <label key={k} className="wide"><span>Replace: {label}</span><input type="file" name={k} accept="application/pdf" /></label>
          ))}
          <button className="button primary" disabled={busy}>Run checks again</button>
        </form>
      )}
    </div>
  )
}

function ReviewForm({ run, onDone }) {
  const [reviewer, setReviewer] = useState('Procurement reviewer')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const noteRef = useRef(null)

  async function decide(action) {
    if (note.trim().length < 3) {
      setError('Write a short note saying what you checked. It goes in the audit trail.')
      noteRef.current?.focus()
      return
    }
    setBusy(true)
    setError(null)
    try {
      await api.review(run.id, { action, reviewer, note })
      await onDone()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="actions review">
      <label><span>Your name</span><input value={reviewer} onChange={(e) => setReviewer(e.target.value)} /></label>
      <label className="wide">
        <span>What did you check?</span>
        <textarea ref={noteRef} rows={2} value={note} onChange={(e) => setNote(e.target.value)}
                  placeholder="e.g. Read the scanned bank letter; IBAN and holder match the form." />
      </label>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="row">
        <button className="button approve" disabled={busy} onClick={() => decide('approve')}>Approve vendor</button>
        <button className="button reject" disabled={busy} onClick={() => decide('reject')}>Reject vendor</button>
      </div>
    </div>
  )
}

function Attempts({ history, current }) {
  return (
    <nav className="attempts" aria-label="Attempts">
      {history.map((h) => (
        <Link key={h.id} to={`/runs/${h.id}`} className={h.id === current ? 'attempt on' : 'attempt'}>
          Attempt {h.attempt}
          <StatusChip status={h.status} pendingKind={h.pending_kind} />
        </Link>
      ))}
    </nav>
  )
}

function auditDetail(detail) {
  if (!detail) return ''
  return Object.entries(detail)
    .filter(([, v]) => v !== null && v !== undefined && !(Array.isArray(v) && !v.length))
    .map(([k, v]) => `${k.replaceAll('_', ' ')}: ${Array.isArray(v) ? v.join(', ') : v}`)
    .join('; ')
}
