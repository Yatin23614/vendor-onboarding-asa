import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, COUNTRIES, waited, when } from '../api.js'
import { can, useAuth } from '../auth.jsx'
import StatusChip from '../components/StatusChip.jsx'
import useTitle from '../useTitle.js'
import FlowArt from '../components/FlowArt.jsx'

const SEGMENTS = [
  { key: 'approved', label: 'Approved', tone: 'approved' },
  { key: 'pending_vendor', label: 'Waiting on vendor', tone: 'vendor' },
  { key: 'pending_review', label: 'Waiting on review', tone: 'review' },
  { key: 'rejected', label: 'Rejected', tone: 'rejected' },
]

export default function Dashboard() {
  useTitle('Dashboard')
  const [runs, setRuns] = useState(null)
  const [stats, setStats] = useState(null)
  const [filter, setFilter] = useState('all')
  const [order, setOrder] = useState('newest')
  const [mine, setMine] = useState(null)
  const [expiring, setExpiring] = useState(null)
  const [error, setError] = useState(null)
  const { user } = useAuth()
  const isReviewer = can(user, 'reviewer')
  const navigate = useNavigate()

  useEffect(() => {
    let alive = true
    const load = () =>
      Promise.all([api.runs(), api.stats(), isReviewer ? api.myDashboard() : null, api.reminders().catch(() => null)])
        .then(([r, s, m, x]) => alive && (setRuns(r), setStats(s), setMine(m), setExpiring(x), setError(null)))
        .catch((e) => alive && setError(e.message))
    // Refresh every 3 s while the page is visible. A dashboard left open in a background tab
    // asks for nothing, and catches up the moment it is shown again.
    const loadIfVisible = () => { if (document.visibilityState === 'visible') load() }
    load()
    const timer = setInterval(loadIfVisible, 3000)
    document.addEventListener('visibilitychange', loadIfVisible)
    return () => {
      alive = false
      clearInterval(timer)
      document.removeEventListener('visibilitychange', loadIfVisible)
    }
  }, [isReviewer])

  if (error && !runs) return <p className="empty">Can't reach the onboarding service: {error}. Is the backend running?</p>
  if (!runs || !stats) return <p className="empty">Loading…</p>

  const latest = runs.filter((r) => !r.superseded_by)
  const shown = latest.filter((r) => {
    if (filter === 'all') return true
    if (filter === 'pending_vendor') return r.status === 'pending' && r.pending_kind === 'vendor_action'
    if (filter === 'pending_review') return r.status === 'pending' && r.pending_kind === 'internal_review'
    return r.status === filter
  })
  if (order === 'riskiest') shown.sort((a, b) => (b.risk_chance ?? -1) - (a.risk_chance ?? -1))
  const decided = SEGMENTS.reduce((n, s) => n + stats.by_status[s.key], 0)

  return (
    <div className="page dashboard-page">
      <section className="dash-head dashboard-hero">
        <div>
          <p className="eyebrow">Your procurement workspace</p>
          <h1>Great partnerships.<br /><span className="accent-violet">Start here.</span></h1>
          <p className="lede">
            {decided === 0
              ? 'No submissions yet. Run a sample to see the process work end to end.'
              : `${decided} submission${decided === 1 ? '' : 's'} processed, ${stats.vendors} vendors on file. Each run takes about ${(stats.avg_duration_ms / 1000).toFixed(1)} seconds.`}
          </p>
        </div>
        {isReviewer && <Link to="/new" className="button primary">New submission</Link>}
        <FlowArt className="dashboard-art" />
      </section>

      <section className="workspace-numbers" aria-label="Onboarding overview">
        <div><span className="accent-cyan">{decided}</span><p>Submissions processed</p></div>
        <div><span className="accent-violet">{stats.by_status.pending_review || 0}</span><p>Ready for a closer look</p></div>
        <div><span className="accent-lime">{stats.vendors}</span><p>Vendors on file</p></div>
      </section>

      {isReviewer && mine && (
        <div className="mine-grid">
          <section className="mine" aria-label="Waiting for your review">
            <h2>Waiting for your review</h2>
            {mine.review_queue.length === 0 ? (
              <p className="muted">Nothing is waiting. You are all caught up.</p>
            ) : (
              <ul>
                {mine.review_queue.map((r) => (
                  <li key={r.id}>
                    <Link to={`/runs/${r.id}`}>{r.vendor_name || 'Unnamed vendor'}</Link>
                    <span className={r.follow_up?.overdue ? 'sub overdue-text' : 'sub'}>
                      waiting {waited(r.created_at)}{r.follow_up?.overdue ? ', overdue' : ''}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section className="mine" aria-label="Your recent actions">
            <h2>Your recent actions</h2>
            {mine.my_actions.length === 0 ? (
              <p className="muted">Nothing yet. What you do shows up here.</p>
            ) : (
              <ul>
                {mine.my_actions.map((a, i) => (
                  <li key={i}>
                    {a.run_id ? <Link to={`/runs/${a.run_id}`}>{a.vendor_name || 'Unnamed vendor'}</Link> : <span>{a.vendor_name || 'No run'}</span>}
                    <span className="sub">{a.action.replaceAll('_', ' ')}, {when(a.at)}</span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      )}

      {expiring && (
        <section className="mine expiring" aria-label="Expiring soon">
          <h2>Expiring soon</h2>
          {expiring.length === 0 ? (
            <p className="muted">No vendor document runs out in the next 30 days.</p>
          ) : (
            <ul>
              {expiring.slice(0, 8).map((x) => (
                <li key={`${x.vendor_id}-${x.kind}`}>
                  <span>
                    {x.legal_name} <span className="sub">{x.vendor_id}</span>
                    <span className="sub">{x.kind === 'insurance' ? 'Insurance certificate' : 'Bank letter'}</span>
                  </span>
                  <span className={x.days_left <= 7 ? 'sub overdue-text' : 'sub'}>
                    {x.days_left < 0 ? `ran out ${x.due_on}` : x.days_left === 0 ? 'runs out today' : `${x.days_left} day${x.days_left === 1 ? '' : 's'} left, ${x.due_on}`}
                  </span>
                </li>
              ))}
            </ul>
          )}
          {expiring.length > 8 && <p className="muted small">and {expiring.length - 8} more</p>}
        </section>
      )}

      {decided > 0 && (
        <section className="mix" aria-label="Submissions by status">
          <div className="mix-bar">
            {SEGMENTS.filter((s) => stats.by_status[s.key]).map((s) => (
              <span key={s.key} className={`mix-seg tone-${s.tone}`} style={{ flexGrow: stats.by_status[s.key] }} />
            ))}
          </div>
          <div className="mix-legend">
            <button className={filter === 'all' ? 'legend on' : 'legend'} aria-pressed={filter === 'all'} onClick={() => setFilter('all')}>
              All <b>{latest.length}</b>
            </button>
            {SEGMENTS.map((s) => (
              <button key={s.key} className={filter === s.key ? 'legend on' : 'legend'} aria-pressed={filter === s.key} onClick={() => setFilter(s.key)}>
                <i className={`dot tone-${s.tone}`} />
                {s.label} <b>{stats.by_status[s.key]}</b>
              </button>
            ))}
          </div>
        </section>
      )}

      <div className="dash-grid">
        <section className="runs">
          <div className="runs-bar">
            <span className="muted small"><strong className="table-title">Vendor submissions</strong>
              {order === 'riskiest' && 'Riskiest first: review these before the others.'}
            </span>
            <div className="segmented" role="group" aria-label="Order">
              <button className={order === 'newest' ? 'on' : ''} aria-pressed={order === 'newest'} onClick={() => setOrder('newest')}>Newest</button>
              <button className={order === 'riskiest' ? 'on' : ''} aria-pressed={order === 'riskiest'} onClick={() => setOrder('riskiest')}>Riskiest</button>
            </div>
          </div>
          {shown.length === 0 ? (
            <p className="empty">Nothing here. {filter !== 'all' && 'Try another filter.'}</p>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>Vendor</th>
                  <th>Status</th>
                  <th className="hide-sm">Why</th>
                  <th className="num">When</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((r) => (
                  // The vendor link is the one tab stop; a click anywhere on the row is a mouse shortcut to it.
                  <tr key={r.id} onClick={() => navigate(`/runs/${r.id}`)}>
                    <td>
                      <Link to={`/runs/${r.id}`} className="vendor-name" onClick={(e) => e.stopPropagation()}>
                        {r.vendor_name || 'Unnamed vendor'}
                      </Link>
                      <span className="sub">
                        {COUNTRIES[r.country] || 'No country'}
                        {r.attempt > 1 && `, attempt ${r.attempt}`}
                        {r.vendor_id && `, ${r.vendor_id}`}
                      </span>
                      {r.risk_band && (
                        <span className={`band band-${r.risk_band}`} title={`Risk score ${Math.round(r.risk_chance * 100)}%`}>
                          {r.risk_band} risk
                        </span>
                      )}
                    </td>
                    <td>
                      <StatusChip status={r.status} pendingKind={r.pending_kind} />
                      {r.follow_up && (
                        <span className={r.follow_up.overdue ? 'sub overdue-text' : 'sub'}>
                          {r.follow_up.overdue ? 'Overdue since' : 'Follow up'}{' '}
                          {new Date(r.follow_up.due).toLocaleDateString([], { day: 'numeric', month: 'short' })}
                        </span>
                      )}
                    </td>
                    <td className="why hide-sm">{r.headline || (r.status === 'running' ? 'Checking now…' : '')}</td>
                    <td className="num">{when(r.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>

        <aside className="issues">
          <h2>Most common problems</h2>
          {stats.top_issues.length === 0 ? (
            <p className="muted">None yet.</p>
          ) : (
            <ol>
              {stats.top_issues.map((issue) => (
                <li key={issue.title}>
                  <span>{issue.title}</span>
                  <b>{issue.count}</b>
                </li>
              ))}
            </ol>
          )}
          <p className="muted small">
            Counted across every attempt, so you can see where vendors get stuck and fix the form or the instructions.
          </p>
        </aside>
      </div>
    </div>
  )
}
