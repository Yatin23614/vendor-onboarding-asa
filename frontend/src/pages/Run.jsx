// The run view: one vendor's onboarding run, live while it runs. This file holds the page frame (loading,
// live updates, the stage rail, attempts, audit trail); the panels are in ./run/.
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api, COUNTRIES, statusLabel, when } from '../api.js'
import StatusChip from '../components/StatusChip.jsx'
import StageDetail from './run/StageDetail.jsx'
import Verdict, { STAMP } from './run/Verdict.jsx'
import { mark, stageStates } from './run/stages.js'
import useTitle from '../useTitle.js'

export default function Run() {
  const { id } = useParams()
  const [run, setRun] = useState(null)
  const [error, setError] = useState(null)
  const [picked, setPicked] = useState(null)
  const [lightAt, setLightAt] = useState(0)
  const spineRef = useRef(null)
  const detailRef = useRef(null)
  useTitle(run ? run.vendor_name || run.id : 'Submission')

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
        {/* Once the verdict shows the same word as its stamp, the chip would only repeat it. */}
        {!(decision && STAMP[decision.status === 'pending' ? decision.pending_kind : decision.status]?.text === statusLabel(run.status, run.pending_kind)) && (
          <StatusChip status={run.status} pendingKind={run.pending_kind} />
        )}
      </header>

      {run.history.length > 1 && <Attempts history={run.history} current={run.id} />}
      {run.superseded_by && (
        <p className="banner">
          The vendor sent corrections after this attempt. <Link to={`/runs/${run.superseded_by}`}>See the latest attempt</Link>
        </p>
      )}

      {run.status === 'approved' && <BankChangedNote runId={run.id} />}

      {/* Always in the page, so a screen reader hears each change of the short status sentence (only that). */}
      <p className="sr-only" role="status">
        {decision ? 'Checks finished.' : errorEvent ? 'The process stopped with an error.'
          : active ? `Step ${active.index + 1} of ${stages.length}: ${active.label}` : 'Starting…'}
      </p>
      {decision ? (
        <Verdict run={run} decision={decision} onChange={load} />
      ) : errorEvent ? (
        <p className="error">The process stopped with an error: {errorEvent.summary}</p>
      ) : (
        <div className="progress glass" aria-hidden="true">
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
              <button onClick={() => { setPicked(s.id); setTimeout(() => detailRef.current?.focus(), 0) }} disabled={s.state === 'waiting'} aria-current={s.id === selected.id}>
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
        <section className="detail" ref={detailRef} tabIndex={-1} aria-label={`Stage: ${selected.label}`}>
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

// After an applied bank change, this run's bank fields are out of date: say so, with the bank now in use
// (masked to its last 4) and a link to the change. If the vendor list can't be loaded, nothing is shown.
function BankChangedNote({ runId }) {
  const [vendor, setVendor] = useState(null)
  useEffect(() => {
    let alive = true
    api.vendors().then((list) => alive && setVendor(list.find((v) => v.run_id === runId && v.bank_change_id) || null))
      .catch(() => null)
    return () => { alive = false }
  }, [runId])
  if (!vendor) return null
  const bank = vendor.current_bank || {}
  const account = bank.account_number || bank.iban
  return (
    <p className="banner bank-changed" role="note">
      Bank details changed on {(vendor.bank_changed_at || '').slice(0, 10)} — see{' '}
      <Link to={`/bank-changes/${encodeURIComponent(vendor.bank_change_id)}`}>{vendor.bank_change_id}</Link>.
      {' '}Now paid into {[bank.bank_name, account && `account ${account}`].filter(Boolean).join(', ')}.
      The bank fields on this run are the old ones.
    </p>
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
