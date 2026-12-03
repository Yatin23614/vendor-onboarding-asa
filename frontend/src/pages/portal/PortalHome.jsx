// The vendor's list of submissions, with a way to add a company and to send a correction.
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../../api.js'
import PortalChip, { dateOf } from '../../components/PortalStatus.jsx'
import useContact from '../../components/contact.jsx'
import { clock } from './steps.js'
import useTitle from '../../useTitle.js'

// What the vendor is told, in plain words. There is no renewal form for the insurance certificate in this phase, so
// that notice says to email it. A new bank letter goes through the bank-details page (same account, new letter;
// two people on our team still check it). Neither goes to "Add your company": that would be a duplicate vendor.
export function noticeText(n, contact) {
  const past = n.days_left < 0
  if (n.kind === 'insurance') {
    return `Your insurance certificate ${past ? 'expired' : 'expires'} on ${n.due_on}. Please email your new certificate${contact ? ` to ${contact}` : ' to the procurement team'}.`
  }
  const when = `Your bank letter ${past ? 'was' : 'will be'} more than a year old on ${n.due_on}.`
  if (n.renew !== 'bank_change') {
    // A record our team added has no bank-details page for this account: same "email it" wording as insurance.
    return `${when} Please email your new bank letter${contact ? ` to ${contact}` : ' to the procurement team'}.`
  }
  return `${when} Send a new bank letter.`
}

export default function PortalHome() {
  useTitle('Your submissions')
  const [runs, setRuns] = useState(null)
  const [error, setError] = useState(null)
  const [canChangeBank, setCanChangeBank] = useState(false)
  const [notices, setNotices] = useState([])
  const [draft, setDraft] = useState(null)
  const contact = useContact()

  useEffect(() => {
    let alive = true
    api.portalRuns().then((r) => alive && setRuns(r)).catch((e) => alive && setError(e.message))
    // Only a vendor with an approved record can ask for a bank change. If this fails, the link is simply left out.
    api.portalBankRecord().then((r) => alive && setCanChangeBank(!!r.approved)).catch(() => null)
    // Documents on the vendor's own approved record that run out soon. If this fails, no notice is shown.
    api.portalNotices().then((n) => alive && setNotices(n)).catch(() => null)
    // A form saved with "Save and finish later" (updated_at is null when there is none: then no card).
    api.portalDraftSaved().then((d) => alive && setDraft(d)).catch(() => null)
    return () => { alive = false }
  }, [])

  return (
    <div className="page narrow">
      <div className="dash-head">
        <div><p className="eyebrow">Your company workspace</p><h1>Your next<br /><span className="accent-violet">chapter starts here.</span></h1><p className="lede">Send your details. Follow your progress. Stay connected.</p></div>
        {runs?.length > 0 && <Link className="button primary" to="/portal/new">Add your company</Link>}
      </div>
      {notices.length > 0 && (
        <ul className="notice-list" aria-label="Documents to renew">
          {notices.map((n) => (
            <li key={n.kind} className="panel expiry-notice">
              <p>{noticeText(n, contact)}</p>
              {n.kind === 'bank_letter' && n.renew === 'bank_change' && <Link className="button primary" to="/portal/bank-change">Send a new bank letter</Link>}
            </li>
          ))}
        </ul>
      )}
      {draft?.updated_at && (
        <section className="panel notice draft-card" aria-labelledby="draft-title">
          <h2 id="draft-title">Your saved form</h2>
          <p className="lede">Saved at {clock(draft.updated_at)}. Files aren't kept in a saved form: attach them again before you send.</p>
          <Link className="button primary" to="/portal/new">Continue your form</Link>
        </section>
      )}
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
                <Link className="vendor-name" to={`/portal/track/${r.id}`}>{r.vendor_name}</Link>
                <span className="sub">Sent {dateOf(r.created_at)}</span>
              </div>
              <PortalChip word={r.status_word} />
              {!r.needs_you && <Link className="button" to={`/portal/track/${r.id}`}>Track your request</Link>}
              {r.needs_you && <Link className="button primary" to={`/portal/track/${r.id}`}>Send the correction</Link>}
              {r.status_word === 'Not approved' && (
                <p className="sub-next small">
                  Questions? {contact
                    ? <a href={`mailto:${contact}?subject=${encodeURIComponent(`Submission ${r.id}`)}`}>Contact procurement</a>
                    : 'Contact the procurement team'} with reference {r.id}.
                </p>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
