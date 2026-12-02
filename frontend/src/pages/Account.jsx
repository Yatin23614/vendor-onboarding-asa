// Any signed-in person: change your password, end every session, see recent sign-ins.
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api.js'
import { useAuth } from '../auth.jsx'
import useTitle from '../useTitle.js'

function agent(ua) {
  if (!ua) return 'Unknown device'
  const browser = /Edg\//.test(ua) ? 'Edge' : /Firefox\//.test(ua) ? 'Firefox' : /Chrome\//.test(ua) ? 'Chrome'
    : /Safari\//.test(ua) ? 'Safari' : 'Browser'
  const os = /Windows/.test(ua) ? 'Windows' : /Android/.test(ua) ? 'Android' : /iPhone|iPad/.test(ua) ? 'iOS'
    : /Mac OS/.test(ua) ? 'macOS' : /Linux/.test(ua) ? 'Linux' : ''
  return os ? `${browser} on ${os}` : browser
}

function ChangePassword({ onChanged }) {
  const [f, setF] = useState({ current: '', next: '', again: '' })
  const [error, setError] = useState(null)
  const [done, setDone] = useState(false)
  const [busy, setBusy] = useState(false)
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value })

  async function submit(event) {
    event.preventDefault()
    setDone(false)
    if (f.next !== f.again) { setError('The two new passwords do not match'); return }
    setBusy(true); setError(null)
    try {
      await api.changePassword(f.current, f.next)
      setF({ current: '', next: '', again: '' }); setDone(true); setBusy(false)
      await onChanged?.()
    } catch (e) { setError(e.message); setBusy(false) }
  }

  return (
    <form className="panel account-form" onSubmit={submit}>
      <h2>Change password</h2>
      <p className="muted small">Use at least 12 characters. Your other sessions end when you change it.</p>
      <label><span>Current password</span>
        <input type="password" autoComplete="current-password" required value={f.current} onChange={set('current')} /></label>
      <label><span>New password</span>
        <input type="password" autoComplete="new-password" required value={f.next} onChange={set('next')} /></label>
      <label><span>Repeat new password</span>
        <input type="password" autoComplete="new-password" required value={f.again} onChange={set('again')} /></label>
      {error && <p className="error" role="alert">{error}</p>}
      {done && <p className="ok-note" role="status">Password changed.</p>}
      <button className="button primary" type="submit" disabled={busy}>Change password</button>
    </form>
  )
}

export default function Account() {
  useTitle('Account')
  const { user, forget, check } = useAuth()
  const navigate = useNavigate()
  const [signIns, setSignIns] = useState(null)
  const [error, setError] = useState(null)
  const temporary = !!user?.must_change_password

  // With a temporary password the server answers only the password change, so wait until it's done.
  useEffect(() => {
    if (!temporary) api.signIns().then(setSignIns).catch((e) => setError(e.message))
  }, [temporary])

  async function changed() {
    if (!temporary) return
    await check()  // the server has lifted the block; /me says so
    navigate('/', { replace: true })
  }

  async function everywhere() {
    setError(null)
    try {
      await api.logoutAll()
      forget()
      navigate('/login')
    } catch (e) { setError(e.message) }
  }

  return (
    <div className="page narrow">
      <h1>Your account</h1>
      <p className="lede">{user?.name} · {user?.email} · {user?.role}</p>
      {temporary && (
        <section className="panel notice" role="alert">
          <h2>Choose a new password before you go on</h2>
          <p>An admin set your current password, so it is only temporary. Pick one only you know. The rest of the app opens once it is changed.</p>
        </section>
      )}

      <div className="account-grid">
        <ChangePassword onChanged={changed} />

        <section className="panel account-form">
          <h2>Sessions</h2>
          <p className="muted small">Sign out on every device, including this one.</p>
          {error && <p className="error" role="alert">{error}</p>}
          <button className="button" type="button" onClick={everywhere}>Sign out everywhere</button>
        </section>
      </div>

      {!temporary && <section className="panel signins">
        <h2>Recent sign-ins</h2>
        {!signIns && !error && <p className="muted">Loading…</p>}
        {signIns?.length === 0 && <p className="muted">No sign-ins yet.</p>}
        <ul>
          {signIns?.map((s, i) => (
            <li key={i} className={`signin ${s.ok ? 'ok' : 'failed'}`}>
              <span className={`chip ${s.ok ? 'chip-approved' : 'chip-rejected'}`}>{s.ok ? 'Signed in' : 'Failed attempt'}</span>
              <span>{new Date(s.at).toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}</span>
              <span className="muted small">{agent(s.user_agent)}{s.ip ? ` · ${s.ip}` : ''}</span>
            </li>
          ))}
        </ul>
      </section>}
    </div>
  )
}
