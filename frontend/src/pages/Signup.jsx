// A vendor makes their own account. A solid card like the sign-in page (glass is for controls only).
import { useEffect, useRef, useState } from 'react'
import { Link, Navigate, useNavigate } from 'react-router-dom'
import { useAuth } from '../auth.jsx'
import { landing } from '../safeNext.js'

export default function Signup() {
  const { user, loading, signUp } = useAuth()
  const navigate = useNavigate()
  const [f, setF] = useState({ name: '', company_name: '', email: '', password: '', again: '' })
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const live = useRef(null)
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value })

  // Move focus to the message so a screen reader reads it and a keyboard user is next to the form.
  useEffect(() => { if (error) live.current?.focus() }, [error])

  if (!loading && user) return <Navigate to={landing(user, '/portal')} replace />

  async function submit(event) {
    event.preventDefault()
    if (f.password !== f.again) { setError('The two passwords do not match'); return }
    setBusy(true)
    setError(null)
    try {
      const { again, ...fields } = f
      const created = await signUp(fields)
      navigate(landing(created, '/portal'), { replace: true })
    } catch (e) {
      setError(e.message)
      setBusy(false)
    }
  }

  return (
    <div className="page login-page signup-page">
      <form className="login-card" onSubmit={submit}>
        <h1>Create your vendor account</h1>
        <p className="lede">Make an account to send your company's documents and follow your onboarding.</p>
        <div className="live" aria-live="polite" ref={live} tabIndex={-1}>
          {error && <p className="error">{error}</p>}
        </div>
        <label><span>Your name</span>
          <input name="name" autoComplete="name" required maxLength={120} value={f.name} onChange={set('name')} /></label>
        <label><span>Company name</span>
          <input name="company_name" autoComplete="organization" required maxLength={200} value={f.company_name} onChange={set('company_name')} /></label>
        <label><span>Email</span>
          <input type="email" name="email" autoComplete="username" required value={f.email} onChange={set('email')} /></label>
        <label><span>Password</span>
          <input type="password" name="password" autoComplete="new-password" required
                 aria-describedby="pw-rule" value={f.password} onChange={set('password')} /></label>
        <p id="pw-rule" className="muted small rule">At least 12 characters, and not the same as your email</p>
        <label><span>Repeat password</span>
          <input type="password" name="again" autoComplete="new-password" required value={f.again} onChange={set('again')} /></label>
        <button className="button primary" type="submit" disabled={busy}>Create account</button>
        <p className="muted small">Already have an account? <Link to="/login">Sign in</Link></p>
      </form>
    </div>
  )
}
