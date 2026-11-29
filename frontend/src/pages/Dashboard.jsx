import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, COUNTRIES, when } from '../api.js'
import StatusChip from '../components/StatusChip.jsx'

const SEGMENTS = [
  { key: 'approved', label: 'Approved', tone: 'approved' },
  { key: 'pending_vendor', label: 'Waiting on vendor', tone: 'vendor' },
  { key: 'pending_review', label: 'Waiting on review', tone: 'review' },
  { key: 'rejected', label: 'Rejected', tone: 'rejected' },
]

export default function Dashboard() {
  const [runs, setRuns] = useState(null)
  const [stats, setStats] = useState(null)
  const [filter, setFilter] = useState('all')
  const [order, setOrder] = useState('newest')
  const [error, setError] = useState(null)
  const navigate = useNavigate()

  useEffect(() => {
    let alive = true
    const load = () =>
      Promise.all([api.runs(), api.stats()])
        .then(([r, s]) => alive && (setRuns(r), setStats(s), setError(null)))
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
  }, [])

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
    <div className="page">
      <section className="dash-head">
        <div>
          <h1>Vendor submissions</h1>
          <p className="lede">
            {decided === 0
              ? 'No submissions yet. Run a sample to see the process work end to end.'
              : `${decided} submission${decided === 1 ? '' : 's'} processed, ${stats.vendors} vendors on file. Each run takes about ${(stats.avg_duration_ms / 1000).toFixed(1)} seconds.`}
          </p>
        </div>
        <Link to="/new" className="button primary">New submission</Link>
      </section>

      {decided > 0 && (
        <section className="mix" aria-label="Submissions by status">
          <div className="mix-bar">
            {SEGMENTS.filter((s) => stats.by_status[s.key]).map((s) => (
              <span key={s.key} className={`mix-seg tone-${s.tone}`} style={{ flexGrow: stats.by_status[s.key] }} />
            ))}
          </div>
          <div className="mix-legend">
            <button className={filter === 'all' ? 'legend on' : 'legend'} onClick={() => setFilter('all')}>
              All <b>{latest.length}</b>
            </button>
            {SEGMENTS.map((s) => (
              <button key={s.key} className={filter === s.key ? 'legend on' : 'legend'} onClick={() => setFilter(s.key)}>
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
            <span className="muted small">
              {order === 'riskiest' ? 'Riskiest first: review these before the others.' : 'Newest first.'}
            </span>
            <div className="segmented" role="group" aria-label="Order">
              <button className={order === 'newest' ? 'on' : ''} onClick={() => setOrder('newest')}>Newest</button>
              <button className={order === 'riskiest' ? 'on' : ''} onClick={() => setOrder('riskiest')}>Riskiest</button>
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
                  <tr key={r.id} onClick={() => navigate(`/runs/${r.id}`)} tabIndex={0}
                      onKeyDown={(e) => e.key === 'Enter' && navigate(`/runs/${r.id}`)}>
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
