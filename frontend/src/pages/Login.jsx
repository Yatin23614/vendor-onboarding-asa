import { useState } from 'react'
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom'
import { useAuth } from '../auth.jsx'
import { landing } from '../safeNext.js'
import useTitle from '../useTitle.js'
import Logo from '../components/Logo.jsx'
import FlowArt from '../components/FlowArt.jsx'

const DEMO = [
  ['Admin', 'admin@example.test', 'demo-password-admin'],
  ['Reviewer', 'reviewer@example.test', 'demo-password-reviewer'],
  ['Viewer', 'viewer@example.test', 'demo-password-viewer'],
  ['Vendor', 'vendor@example.test', 'demo-password-vendor'],
]

export default function Login() {
  useTitle('Sign in')
  const { user, demo, signup, loading, signIn } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)

  if (!loading && user) return <Navigate to={landing(user)} replace />

  async function submit(event) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const who = await signIn(email, password)
      navigate(landing(who), { replace: true })
    } catch (e) {
      setError(e.message)
      setBusy(false)
    }
  }

  return (
    <div className="page login-page login-experience">
      <section className="login-intro" aria-labelledby="welcome-title">
        <Logo size={28} className="intro-brand" />
        <div className="intro-copy">
          <p className="eyebrow">A better beginning, together</p>
          <h1 id="welcome-title"><span className="accent-cyan">Your company.</span><br /><span className="accent-violet">Your next step.</span><br />All connected.</h1>
          <p className="intro-description">One place for your documents, your details, and the people who help you get started.</p>
        </div>
        <FlowArt />
        <p className="intro-footnote">From first submission to a working partnership.</p>
      </section>
      <form className="login-card" onSubmit={submit}>
        <p className="eyebrow">Your workspace awaits</p>
        <h2 className="login-title">Welcome back.</h2>
        <p className="lede">Use the account your admin gave you.</p>
        {location.state?.passwordReset && <p role="status">Your password has been changed. Sign in with your new password.</p>}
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
        <p className="small"><Link to="/forgot-password">Forgot password?</Link></p>
        {signup && <p className="muted small"><Link to="/signup">New vendor? Create an account</Link></p>}
        <p className="auth-policy-links small">Read our <Link to="/policies/privacy">Privacy Policy</Link> and <Link to="/policies/terms">Terms of Use</Link>.</p>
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
