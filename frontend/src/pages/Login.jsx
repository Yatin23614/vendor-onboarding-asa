import { useState } from 'react'
import { Navigate, useNavigate, useSearchParams } from 'react-router-dom'
import { useAuth } from '../auth.jsx'
import { safeNext } from '../safeNext.js'

const DEMO = [
  ['Admin', 'admin@example.test', 'demo-password-admin'],
  ['Reviewer', 'reviewer@example.test', 'demo-password-reviewer'],
  ['Viewer', 'viewer@example.test', 'demo-password-viewer'],
]

export default function Login() {
  const { user, demo, loading, signIn } = useAuth()
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const next = safeNext(params.get('next'))

  if (!loading && user) return <Navigate to={next} replace />

  async function submit(event) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await signIn(email, password)
      navigate(next, { replace: true })
    } catch (e) {
      setError(e.message)
      setBusy(false)
    }
  }

  return (
    <div className="page login-page">
      <form className="login-card" onSubmit={submit}>
        <h1>Sign in</h1>
        <p className="lede">Use the account your admin gave you.</p>
        {error && <p className="error" role="alert">{error}</p>}
        <label>
          <span>Email</span>
          <input type="email" name="email" autoComplete="username" required value={email}
                 onChange={(e) => setEmail(e.target.value)} />
        </label>
        <label>
          <span>Password</span>
          <input type="password" name="password" autoComplete="current-password" required value={password}
                 onChange={(e) => setPassword(e.target.value)} />
        </label>
        <button className="button primary" type="submit" disabled={busy}>Sign in</button>
        {demo && (
          <div className="demo-accounts">
            <h2>Demo accounts</h2>
            <p className="muted small">Tap one to fill in the form.</p>
            <ul>
              {DEMO.map(([role, mail, pass]) => (
                <li key={mail}>
                  <button type="button" className="demo-account" onClick={() => { setEmail(mail); setPassword(pass) }}>
                    <span className="demo-role">{role}</span>
                    <span className="demo-mail">{mail}</span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
      </form>
    </div>
  )
}
