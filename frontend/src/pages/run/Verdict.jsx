// The decision box at the top of a finished run, and what can be done from it: send the vendor's
// corrections, or (for a run waiting on review) approve or reject with a note for the audit trail.
import { useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, DOC_LABELS } from '../../api.js'
import { can, useAuth } from '../../auth.jsx'
import { Email, PERCENT } from './shared.jsx'
import { PHONE_HINT } from '../../phone.js'

export const STAMP = {
  approved: { text: 'Approved', tone: 'approved' },
  vendor_action: { text: 'Action needed', tone: 'vendor' },
  internal_review: { text: 'In review', tone: 'review' },
  rejected: { text: 'Rejected', tone: 'rejected' },
}

export default function Verdict({ run, decision, onChange }) {
  const { user } = useAuth()
  const canAct = can(user, 'reviewer')  // the server refuses a viewer anyway; don't offer what won't work
  const key = decision.status === 'pending' ? decision.pending_kind : decision.status
  const stamp = STAMP[key]
  const message = run.result.message
  // A hard stop decides alone: review items and the risk score change nothing, so they must not read as open work.
  // A reviewer's own Reject is not a hard stop: the run had none, and staff still need its risk score.
  const hardStop = decision.status === 'rejected' && !run.result.review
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
          {/* One hard stop is already the headline above: listing it again would only repeat it. */}
          {!(decision.blockers.length === 1 && decision.blockers[0].reason === decision.headline) && (
            <Reasons title="Hard stops" items={decision.blockers.map((b) => b.reason)} />
          )}
          <Reasons title="Asked from the vendor" items={decision.requests} />
          <Reasons title={hardStop ? 'Also found (no review needed: the hard stop decided)' : 'For the reviewer to check'}
                   items={decision.review_items.map((r) => r.reason)} />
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
            {decision.counts.passed} checks passed.{run.result.risk && (hardStop
              ? ' Risk score not used: the hard stop decided.'
              : ` Risk score ${PERCENT(run.result.risk.chance)} (${run.result.risk.band}).`)} Took {(run.result.duration_ms / 1000).toFixed(1)} seconds.
          </p>
        </div>
      </div>
      {message && (
        <details className="verdict-email">
          <summary>Email sent to the vendor</summary>
          <Email message={message} />
        </details>
      )}
      {canAct && !run.superseded_by && run.status === 'pending' && run.pending_kind === 'vendor_action' && (
        // A run stored before the app became India-only (ADR-0009) can't be corrected; the server refuses it too.
        run.country && run.country !== 'IN'
          ? <p className="muted small outside-india">This vendor is registered outside India, so this submission can't
              be corrected here any more. Contact the vendor directly if anything needs to change.</p>
          : <VendorFix run={run} />
      )}
      {canAct && run.status === 'pending' && run.pending_kind === 'internal_review' && <ReviewForm run={run} onDone={onChange} />}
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

function VendorFix({ run }) {
  const { demo } = useAuth()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  // The canned corrections exist only for sample vendors, and only in demo mode (a live site has no samples).
  const isSample = demo && ((run.source || '').startsWith('sample:') || run.parent_id)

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
    for (const k of ['account_holder', 'account_number', 'ifsc']) if (v(k)) bank[k] = v(k)
    if (Object.keys(bank).length) patch.bank = bank
    if (v('phone')) patch.contact = { phone: v('phone') }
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
          <label><span>Corrected GSTIN</span><input name="tax_id" /></label>
          <label><span>Account holder</span><input name="account_holder" /></label>
          <label><span>Account number</span><input name="account_number" /></label>
          <label><span>IFSC code</span><input name="ifsc" /></label>
          <label><span>Contact phone</span><input name="phone" type="tel" maxLength={40} aria-describedby="fix-phone-hint" /></label>
          <p className="muted small wide" id="fix-phone-hint">Phone: {PHONE_HINT} If you change the bank or contact details, someone else must approve the run.</p>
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
  const { user } = useAuth()
  // The server refuses approval by whoever sent this run or changed its bank or contact details in a
  // correction (two people): run.cannot_approve is the same list it checks.
  const changedByMe = (run.cannot_approve || []).includes(user?.email)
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
      await api.review(run.id, { action, note })
      await onDone()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="actions review">
      <p className="muted small signed-as">Signed as <b>{user?.name || user?.email}</b></p>
      <label className="wide">
        <span>What did you check?</span>
        <textarea ref={noteRef} rows={2} value={note} onChange={(e) => setNote(e.target.value)}
                  placeholder="e.g. Read the scanned bank letter; account number and holder match the form." />
      </label>
      {changedByMe && (
        <p className="small" id="review-self">You sent this submission, or changed its bank or contact details in a correction, so someone else must approve this run. You can still reject it.</p>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="row">
        <button className="button approve" disabled={busy || changedByMe} aria-describedby={changedByMe ? 'review-self' : undefined}
                onClick={() => decide('approve')}>Approve vendor</button>
        <button className="button reject" disabled={busy} onClick={() => decide('reject')}>Reject vendor</button>
      </div>
    </div>
  )
}
