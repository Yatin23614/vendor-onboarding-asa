// Staff: the queue of bank-detail change requests, and one request with its two-person approval.
// The server decides who may do what; this page only hides what a role can't use. Account numbers and IBANs
// arrive already masked to their last 4 characters.
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api, COUNTRIES } from '../api.js'
import { can, useAuth } from '../auth.jsx'
import { CheckList } from './run/StageDetail.jsx'
import { Fact } from './run/shared.jsx'
import { labelOf } from '../components/VendorFields.jsx'
import { PHONE_HINT, phoneOk } from '../phone.js'
import useTitle from '../useTitle.js'

const STATUS = {
  blocked: ['Stopped by the checks', 'rejected'],
  needs_vendor: ['Waiting on the vendor', 'vendor'],
  awaiting_first: ['Waiting for a first approval', 'review'],
  awaiting_second: ['Waiting for a second person', 'review'],
  applied: ['Applied', 'approved'],
  rejected: ['Rejected', 'rejected'],
}
const OPEN = ['needs_vendor', 'awaiting_first', 'awaiting_second']
const ACTIONS = {
  bank_change_requested: 'Requested by the vendor',
  bank_change_replaced: 'Replaced by a newer request',
  bank_change_approved: 'First approval',
  bank_change_applied: 'Second person confirmed; details applied',
  bank_change_rejected: 'Rejected',
  vendor_notified: 'Email queued for the vendor',
}
const CALLED = 'I called the vendor on the phone number we already hold and they confirmed this change'
const OWN = 'You approved this; another person must confirm'

const stamp = (iso) => (iso ? new Date(iso).toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '')
const StatusChip = ({ status }) => {
  const [text, tone] = STATUS[status] || [status, 'running']
  return <span className={`chip chip-${tone}`}>{text}</span>
}

export default function BankChanges() {
  useTitle('Bank changes')
  const [rows, setRows] = useState(null)
  const [error, setError] = useState(null)
  const [filter, setFilter] = useState('')

  useEffect(() => {
    let alive = true
    setError(null)
    api.bankChanges(filter).then((r) => alive && setRows(r)).catch((e) => alive && setError(e.message))
    return () => { alive = false }
  }, [filter])

  return (
    <div className="page narrow">
      <div className="dash-head">
        <h1>Bank changes</h1>
        <label className="inline-filter">
          <span>Show</span>
          <select value={filter} onChange={(e) => { setRows(null); setFilter(e.target.value) }}>
            <option value="">All requests</option>
            <option value="awaiting_first">Waiting for a first approval</option>
            <option value="awaiting_second">Waiting for a second person</option>
            <option value="needs_vendor">Waiting on the vendor</option>
            <option value="applied">Applied</option>
            <option value="rejected">Rejected</option>
            <option value="blocked">Stopped by the checks</option>
          </select>
        </label>
      </div>
      <p className="lede">A vendor asks to be paid into a new account. One person approves after phoning the vendor, and a different person confirms. Until then we pay into the old account.</p>
      {error && <p className="error" role="alert">{error}</p>}
      {!rows && !error && <p className="empty" role="status">Loading…</p>}
      {rows?.length === 0 && <p className="empty">No bank change requests{filter ? ' with this status' : ' yet'}.</p>}
      {rows?.length > 0 && (
        <ul className="sub-list">
          {rows.map((r) => (
            <li key={r.id} className="sub-row panel">
              <div className="sub-main">
                <Link className="vendor-name" to={`/bank-changes/${encodeURIComponent(r.id)}`}>{r.legal_name || r.vendor_id}</Link>
                <span className="sub">{r.id} · asked {stamp(r.created_at)}</span>
              </div>
              <StatusChip status={r.status} />
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

// Requests made before the app became India-only (ADR-0009) may hold these; they are shown as stored.
const OLD_LABELS = { routing_number: 'ABA routing number', sort_code: 'Sort code', iban: 'IBAN', swift: 'BIC / SWIFT' }

function BankBlock({ title, bank }) {
  const country = bank?.bank_country
  const keys = ['account_holder', 'bank_name', 'account_number', 'ifsc', 'routing_number', 'sort_code', 'iban', 'swift']
  return (
    <section className="bank-block" aria-label={title}>
      <h3>{title}</h3>
      {bank ? (
        <dl className="facts compact">
          {keys.filter((k) => bank[k]).map((k) => <Fact key={k} k={OLD_LABELS[k] || labelOf(k)} v={bank[k]} />)}
          {country && <Fact k="Country" v={COUNTRIES[country] || country} />}
        </dl>
      ) : <p className="muted small">Not shown: these details are now the ones in use.</p>}
    </section>
  )
}

export function BankChangeDetail() {
  const { id } = useParams()
  const { user } = useAuth()
  const [row, setRow] = useState(null)
  const [error, setError] = useState(null)       // the page could not load
  const [actionError, setActionError] = useState(null)
  const [busy, setBusy] = useState(false)
  const [called, setCalled] = useState(false)
  const [number, setNumber] = useState('')
  const [source, setSource] = useState('')
  const [note, setNote] = useState('')
  const [why, setWhy] = useState('')
  const statusRef = useRef(null)
  const alertRef = useRef(null)
  const [focusTick, setFocusTick] = useState(0)
  useTitle(row ? `Bank change for ${row.legal_name || row.vendor_id}` : 'Bank change')

  const load = useCallback(() => api.bankChange(id).then(setRow), [id])
  useEffect(() => {
    let alive = true
    setRow(null); setError(null)
    api.bankChange(id).then((r) => alive && setRow(r)).catch((e) => alive && setError(e))
    return () => { alive = false }
  }, [id])
  useEffect(() => { if (focusTick) statusRef.current?.focus() }, [focusTick])
  useEffect(() => { if (actionError) alertRef.current?.focus() }, [actionError])

  async function act(call, after) {
    setBusy(true); setActionError(null)
    try {
      setRow(await call())
      after?.()
      setFocusTick((n) => n + 1)
    } catch (e) {
      setActionError(e.message)
      if (e.status === 409) load().catch(() => null)  // someone else moved it: show where it stands now
    } finally {
      setBusy(false)
    }
  }

  if (error) {
    return (
      <div className="page narrow">
        <section className="panel notice" role="alert">
          <h1>{error.status === 404 ? "We couldn't find that request." : "We couldn't open that request."}</h1>
          {error.status !== 404 && <p className="lede">{error.message}</p>}
          <Link className="button" to="/bank-changes">Back to bank changes</Link>
        </section>
      </div>
    )
  }
  if (!row) return <p className="empty" role="status">Loading…</p>

  const reviewer = can(user, 'reviewer')
  const isOpen = OPEN.includes(row.status)
  const mine = row.first_by === user.id
  const [statusText] = STATUS[row.status] || [row.status]
  const waitingFirst = row.status === 'awaiting_first'
  const noPhone = !row.contact_phone
  const waitingSecond = row.status === 'awaiting_second'

  return (
    <div className="page narrow">
      <Link className="back" to="/bank-changes">Bank changes</Link>
      <h1>{row.legal_name || row.vendor_id}</h1>
      <p className="sub">Change of bank details · {row.id} · vendor {row.vendor_id} · asked {stamp(row.created_at)}</p>
      <h2 className="sr-only">Change of bank details</h2>

      <section className="panel bank-older-panel" aria-labelledby="bc-status">
        <h2 id="bc-status" ref={statusRef} tabIndex={-1}>{statusText}</h2>
        <p className="bank-who">
          <StatusChip status={row.status} />
          {row.first_by_name && <span> First approval: {row.first_by_name}{row.first_at ? `, ${stamp(row.first_at)}` : ''}.</span>}
          {row.second_by_name && <span> Confirmed by {row.second_by_name}{row.second_at ? `, ${stamp(row.second_at)}` : ''}.</span>}
          {row.rejected_by_name && <span> Rejected by {row.rejected_by_name}.</span>}
        </p>
        {row.note && <p className="small"><b>First approver's note:</b> {row.note}</p>}
        {row.reject_note && <p className="small"><b>Reason:</b> {row.reject_note}</p>}
      </section>

      <section className="panel bank-compare" aria-label="Old and new bank details">
        {row.status === 'applied' ? <BankBlock title="Bank details now in use" bank={row.bank} /> : (
          <>
            <BankBlock title="New bank details (requested)" bank={row.bank} />
            <BankBlock title="Bank details in use now" bank={row.old_bank} />
          </>
        )}
        {reviewer && row.has_letter && (
          <p className="wide-row">
            <a href={`/api/bank-changes/${encodeURIComponent(row.id)}/letter`} target="_blank" rel="noopener noreferrer">Open the bank letter (PDF)</a>
          </p>
        )}
      </section>

      <section className="panel bank-older-panel" aria-labelledby="bc-checks">
        <h2 id="bc-checks">Checks</h2>
        {row.checks?.length ? <CheckList checks={row.checks} /> : <p className="muted">No checks were recorded.</p>}
      </section>

      {reviewer && isOpen && (
        <section className="panel bank-decide" aria-labelledby="bc-decide">
          <h2 id="bc-decide">Your decision</h2>
          {actionError && <p className="error" role="alert" tabIndex={-1} ref={alertRef}>{actionError}</p>}
          {waitingFirst && (
            <form onSubmit={(e) => { e.preventDefault(); act(() => api.approveBankChange(row.id, note.trim(), noPhone ? { called_number: number.trim(), number_source: source.trim() } : {}), () => { setCalled(false); setNote(''); setNumber(''); setSource('') }) }}>
              <OnFile row={row} />
              {noPhone && (
                <>
                  <label className="field">
                    <span>Number you called</span>
                    <input type="tel" maxLength={40} value={number} onChange={(e) => setNumber(e.target.value)}
                           aria-describedby="bc-number-hint" aria-invalid={number.trim() && !phoneOk(number) ? true : undefined} />
                    <span className="field-hint" id="bc-number-hint">{PHONE_HINT}</span>
                  </label>
                  <label className="field">
                    <span>Where did this number come from? (at least 10 characters)</span>
                    <input type="text" maxLength={200} value={source} onChange={(e) => setSource(e.target.value)} />
                  </label>
                </>
              )}
              <label className="check-line">
                <input type="checkbox" checked={called} onChange={(e) => setCalled(e.target.checked)} aria-describedby="bc-on-file" />
                <span>{CALLED}</span>
              </label>
              <label className="field">
                <span>Note for the record</span>
                <textarea rows={2} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} />
              </label>
              <button className="button approve" type="submit" disabled={!called || busy || (noPhone && (!phoneOk(number) || source.trim().length < 10))}>Approve</button>
            </form>
          )}
          {waitingSecond && (
            <div>
              <p className="small" id="bc-confirm-help">
                {mine ? OWN : 'The first approval says the vendor confirmed this change by phone. Confirming makes the new details the ones we pay.'}
              </p>
              <button className="button approve" type="button" disabled={mine || busy} aria-describedby="bc-confirm-help"
                      onClick={() => act(() => api.confirmBankChange(row.id))}>Confirm</button>
            </div>
          )}
          {isOpen && (
            <form className="bank-reject" onSubmit={(e) => { e.preventDefault(); act(() => api.rejectBankChange(row.id, why.trim()), () => setWhy('')) }}>
              <label className="field">
                <span>Reason for rejecting (staff only; the vendor is not told why)</span>
                <textarea rows={2} maxLength={1000} value={why} onChange={(e) => setWhy(e.target.value)} />
              </label>
              <button className="button reject" type="submit" disabled={busy || why.trim().length < 3}>Reject request</button>
            </form>
          )}
        </section>
      )}

      {row.history?.length > 0 && (
        <section className="panel bank-older-panel" aria-labelledby="bc-history">
          <h2 id="bc-history">History</h2>
          <ol className="bank-history">
            {row.history.map((h, i) => (
              <li key={i}><span className="sub">{stamp(h.at)}</span> <span>{ACTIONS[h.action] || h.action}</span>{h.actor ? <span className="muted"> · {h.actor}</span> : null}</li>
            ))}
          </ol>
        </section>
      )}
    </div>
  )
}

// The contact on the vendor's approved run: the number to call. It never comes from the request itself.
function OnFile({ row }) {
  return (
    <div className="on-file" id="bc-on-file">
      <b>Call the number we already hold</b>
      {row.contact_phone ? (
        <dl>
          <dt>Phone</dt><dd><a href={`tel:${row.contact_phone.replace(/[^+\d]/g, '')}`}>{row.contact_phone}</a></dd>
          {row.contact_name && <><dt>Contact</dt><dd>{row.contact_name}</dd></>}
          {row.contact_email && <><dt>Email</dt><dd>{row.contact_email}</dd></>}
        </dl>
      ) : (
        <p className="small">No phone number is on file. Find the number through another trusted route, then enter it below with where it came from. Or reject the request.</p>
      )}
      {row.run_id && <p className="small"><Link to={`/runs/${encodeURIComponent(row.run_id)}`}>From the approved run {row.run_id}</Link></p>}
    </div>
  )
}
