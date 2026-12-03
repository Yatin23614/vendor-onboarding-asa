import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { request } from '../api.js'
import { useAuth } from '../auth.jsx'
import useTitle from '../useTitle.js'

export default function PasswordRecovery({ reset = false }) {
  useTitle(reset ? 'Reset password' : 'Forgot password')
  const { forget, loading } = useAuth()
  const navigate = useNavigate()
  const [token] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get('token') || '')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  useEffect(() => {
    if (reset && !loading && window.location.hash) window.history.replaceState(window.history.state, '', window.location.pathname)
  }, [reset, loading])

  async function submit(event) {
    event.preventDefault()
    setError('')
    if (reset && password !== confirm) { setError('The passwords do not match.'); return }
    setBusy(true)
    try {
      const body = await request(`/api/auth/${reset ? 'reset-password' : 'forgot-password'}`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(reset ? { token, password } : { email }),
      })
      if (reset) {
        forget()
        navigate('/login', { replace: true, state: { passwordReset: true } })
        return
      }
      setMessage(body.message || 'Your password has been changed. Sign in with your new password.')
      setPassword('')
      setConfirm('')
      setDone(true)
    } catch (e) { setError(e.message) }
    finally { setBusy(false) }
  }

  if (loading) return <p className="empty" role="status">Loading…</p>

  return <div className="page narrow recovery-page">
    <section className="panel">
      <p className="eyebrow">Your account</p>
      <h1>{reset ? 'Choose a new password' : 'Forgot password?'}</h1>
      {done ? <p role="status">{message}</p> : reset && !token ? <p role="alert">This reset link is missing or has expired. <Link to="/forgot-password">Request a new link</Link>.</p> : <>
        <p className="lede">{reset ? 'Use at least 12 characters. Your other sessions will be signed out.' : 'Enter your account email to request a password reset link.'}</p>
        <form className="recovery-form" onSubmit={submit}>
          {reset ? <>
            <label><span>New password</span><input type="password" autoComplete="new-password" minLength={12} maxLength={256} required value={password} onChange={(e) => setPassword(e.target.value)} /></label>
            <label><span>Confirm new password</span><input type="password" autoComplete="new-password" minLength={12} maxLength={256} required value={confirm} onChange={(e) => setConfirm(e.target.value)} /></label>
          </> : <label><span>Email</span><input type="email" autoComplete="email" maxLength={200} required value={email} onChange={(e) => setEmail(e.target.value)} /></label>}
          {error && <p className="error" role="alert">{error}</p>}
          <button type="submit" className="button primary" disabled={busy}>{busy ? 'Please wait…' : reset ? 'Reset password' : 'Request reset link'}</button>
        </form>
        {reset && <p className="small"><Link to="/forgot-password">Request another reset link</Link></p>}
      </>}
      <p className="small"><Link to="/login">Back to sign in</Link></p>
    </section>
  </div>
}
