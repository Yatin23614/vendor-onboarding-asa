// The vendor's list of submissions, with a way to add a company and to send a correction.
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../../api.js'
import PortalChip, { dateOf } from '../../components/PortalStatus.jsx'

export default function PortalHome() {
  const [runs, setRuns] = useState(null)
  const [error, setError] = useState(null)
  const [canChangeBank, setCanChangeBank] = useState(false)

  useEffect(() => {
    let alive = true
    api.portalRuns().then((r) => alive && setRuns(r)).catch((e) => alive && setError(e.message))
    // Only a vendor with an approved record can ask for a bank change. If this fails, the link is simply left out.
    api.portalBankRecord().then((r) => alive && setCanChangeBank(!!r.approved)).catch(() => null)
    return () => { alive = false }
  }, [])

  return (
    <div className="page narrow">
      <div className="dash-head">
        <h1>Your submissions</h1>
        {runs?.length > 0 && <Link className="button primary" to="/portal/new">Add your company</Link>}
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      {!runs && !error && <p className="empty" role="status">Loading…</p>}
      {runs?.length === 0 && (
        <section className="panel notice">
          <p className="lede">You haven't added your company yet. It takes about five minutes.</p>
          <Link className="button primary" to="/portal/new">Add your company</Link>
        </section>
      )}
      {canChangeBank && (
        <section className="panel notice bank-link" aria-labelledby="bank-link-title">
          <h2 id="bank-link-title">Bank details</h2>
          <p className="lede">Moving to a new bank account? Ask us to change where we pay you. Two people on our team check every change.</p>
          <Link className="button" to="/portal/bank-change">Change bank details</Link>
        </section>
      )}
      {runs?.length > 0 && (
        <ul className="sub-list">
          {runs.map((r) => (
            <li key={r.id} className={`sub-row panel${r.needs_you ? ' needs-you' : ''}`}>
              <div className="sub-main">
                <Link className="vendor-name" to={`/portal/runs/${r.id}`}>{r.vendor_name}</Link>
                <span className="sub">Sent {dateOf(r.created_at)}</span>
              </div>
              <PortalChip word={r.status_word} />
              {r.needs_you && <Link className="button primary" to={`/portal/runs/${r.id}`}>Send the correction</Link>}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
