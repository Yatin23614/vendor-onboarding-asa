import { useState } from 'react'
import { Link, Navigate, useNavigate, useSearchParams } from 'react-router-dom'
import { useAuth } from '../auth.jsx'
import { landing } from '../safeNext.js'
import useTitle from '../useTitle.js'
import Logo from '../components/Logo.jsx'

const DEMO = [
  ['Admin', 'admin@example.test', 'demo-password-admin'],
  ['Reviewer', 'reviewer@example.test', 'demo-password-reviewer'],
  ['Viewer', 'viewer@example.test', 'demo-password-viewer'],
  ['Vendor', 'vendor@example.test', 'demo-password-vendor'],
]

export default function Login() {
  useTitle('Sign in')
  const { user, demo, signup, loading, signIn } = useAuth()
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const asked = params.get('next')

  if (!loading && user) return <Navigate to={landing(user, asked)} replace />

  async function submit(event) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const who = await signIn(email, password)
      navigate(landing(who, asked), { replace: true })
    } catch (e) {
      setError(e.message)
      setBusy(false)
    }
  }

  return (
    <div className="page login-page">
      <form className="login-card" onSubmit={submit}>
        <Logo size={32} className="brand" />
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
        {signup && <p className="muted small"><Link to="/signup">New vendor? Create an account</Link></p>}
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
