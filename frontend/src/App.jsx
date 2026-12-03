import PasswordRecovery from './pages/PasswordRecovery.jsx'
import { useEffect, useRef, useState } from 'react'
import { NavLink, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import useTitle from './useTitle.js'
import Account from './pages/Account.jsx'
import Signup from './pages/Signup.jsx'
import PortalHome from './pages/portal/PortalHome.jsx'
import PortalNew from './pages/portal/PortalNew.jsx'
import PortalRun from './pages/portal/PortalRun.jsx'
import Login from './pages/Login.jsx'
import Users from './pages/Users.jsx'
import { can, isVendor, RequireRole, RequireVendor, useAuth } from './auth.jsx'
import Dashboard from './pages/Dashboard.jsx'
import BankChanges, { BankChangeDetail } from './pages/BankChanges.jsx'
import BankChange from './pages/portal/BankChange.jsx'
import Models from './pages/Models.jsx'
import NewRun from './pages/NewRun.jsx'
import Run from './pages/Run.jsx'
import Logo from './components/Logo.jsx'
import Footer from './components/Footer.jsx'
import Policies from './pages/Policies.jsx'

const LINKS = [
  { to: '/', label: 'Dashboard', end: true,
    icon: <path d="M4 13h6V4H4zm10 7h6v-9h-6zM4 20h6v-4H4zm10-11h6V4h-6z" /> },
  { to: '/bank-changes', label: 'Bank changes',
    icon: <path d="M3 10l9-6 9 6M5 10v8M9.5 10v8M14.5 10v8M19 10v8M3 21h18" /> },
  { to: '/models', label: 'Models',
    icon: <path d="M12 3l8 4.5v9L12 21l-8-4.5v-9zm0 0v18M4 7.5l8 4.5 8-4.5" /> },
  { to: '/new', label: 'New submission', cta: true,
    icon: <path d="M12 5v14M5 12h14" />, min: 'reviewer' },
  { to: '/users', label: 'Users', min: 'admin',
    icon: <path d="M16 20v-1.5a3.5 3.5 0 00-3.5-3.5h-3A3.5 3.5 0 006 18.5V20M11 12a3 3 0 100-6 3 3 0 000 6zm9 8v-1.5a3.5 3.5 0 00-2.5-3.3M15.5 6.2a3 3 0 010 5.6" /> },
]

const VENDOR_LINKS = [
  { to: '/portal', label: 'Your company',
    icon: <path d="M4 20V8l8-4 8 4v12M9 20v-6h6v6M9 10h.01M15 10h.01" /> },
  { to: '/account', label: 'Account',
    icon: <path d="M12 12a4 4 0 100-8 4 4 0 000 8zm-7 8a7 7 0 0114 0" /> },
]

function Links({ icons }) {
  const { user } = useAuth()
  return (isVendor(user) ? VENDOR_LINKS : LINKS).filter((l) => !l.min || can(user, l.min)).map((l) => (
    <NavLink key={l.to} to={l.to} end={l.end} className={l.cta ? 'nav-cta' : undefined}>
      {icons && (
        <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" fill="none" stroke="currentColor"
             strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">{l.icon}</svg>
      )}
      <span>{icons && l.cta ? 'New' : l.label}</span>
    </NavLink>
  ))
}

function UserMenu() {
  const { user, signOut } = useAuth()
  const [open, setOpen] = useState(false)
  const box = useRef(null)
  const button = useRef(null)
  const navigate = useNavigate()

  useEffect(() => {
    if (!open) return
    const away = (e) => !box.current?.contains(e.target) && setOpen(false)
    const esc = (e) => { if (e.key === 'Escape') { setOpen(false); button.current?.focus() } }
    document.addEventListener('mousedown', away)
    document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('mousedown', away); document.removeEventListener('keydown', esc) }
  }, [open])

  if (!user) return null
  return (
    <div className="user-menu" ref={box} onBlur={(e) => e.relatedTarget && !box.current.contains(e.relatedTarget) && setOpen(false)}>
      <button className="user-button" ref={button} aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="user-name">{user.name}</span>
        <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor"
             strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M6 9l6 6 6-6" /></svg>
      </button>
      {open && (
        <div className="menu">
          <p className="menu-who small muted">{user.email} · {user.role}</p>
          <button onClick={() => { setOpen(false); navigate('/account') }}>Account</button>
          <button onClick={async () => { setOpen(false); await signOut(); navigate('/login') }}>Sign out</button>
        </div>
      )}
    </div>
  )
}

// A new page starts at the top (a long form step left the next page scrolled part-way down).
function ScrollToTop() {
  const { pathname } = useLocation()
  useEffect(() => { window.scrollTo(0, 0) }, [pathname])
  return null
}

function NotFound() {
  useTitle('Page not found')
  return <p className="empty">This page doesn't exist. Go back to the dashboard.</p>
}

function Guarded({ min, allowVendor, children }) {
  return <RequireRole min={min} allowVendor={allowVendor}>{children}</RequireRole>
}

export default function App() {
  const { user } = useAuth()
  if (!user) {
    return (
      <div className="shell public-shell">
        <a className="skip" href="#main" onClick={(e) => { e.preventDefault(); document.getElementById('main')?.focus() }}>Skip to content</a>
        <main id="main" tabIndex={-1}>
          <ScrollToTop />
          <Routes>
            <Route path="/login" element={<Login />} />
            <Route path="/signup" element={<Signup />} />
            <Route path="/forgot-password" element={<PasswordRecovery key="forgot" />} />
            <Route path="/reset-password" element={<PasswordRecovery key="reset" reset />} />
            <Route path="/policies" element={<Policies />} />
            <Route path="/policies/:slug" element={<Policies />} />
            <Route path="*" element={<RequireRole min="viewer" />} />
          </Routes>
        </main>
        <Footer />
      </div>
    )
  }
  return (
    <div className="shell">
      <a className="skip" href="#main" onClick={(e) => { e.preventDefault(); document.getElementById('main')?.focus() }}>Skip to content</a>
      <ScrollToTop />
      <header className="topbar glass">
        <NavLink to={isVendor(user) ? '/portal' : '/'} className="wordmark">
          <Logo size={24} />
        </NavLink>
        <nav className="nav nav-top" aria-label="Main"><Links /></nav>
        <UserMenu />
      </header>
      <nav className="nav nav-tabs glass" aria-label="Main"><Links icons /></nav>
      <main id="main" tabIndex={-1}>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/signup" element={<Signup />} />
            <Route path="/forgot-password" element={<PasswordRecovery key="forgot" />} />
            <Route path="/reset-password" element={<PasswordRecovery key="reset" reset />} />
          <Route path="/policies" element={<Policies />} />
          <Route path="/policies/:slug" element={<Policies />} />
          <Route path="/portal" element={<RequireVendor><PortalHome /></RequireVendor>} />
          <Route path="/portal/new" element={<RequireVendor><PortalNew /></RequireVendor>} />
          <Route path="/portal/bank-change" element={<RequireVendor><BankChange /></RequireVendor>} />
          <Route path="/portal/track/:id" element={<RequireVendor><PortalRun /></RequireVendor>} />
          <Route path="/portal/runs/:id" element={<RequireVendor><PortalRun /></RequireVendor>} />
          <Route path="/" element={<Guarded min="viewer"><Dashboard /></Guarded>} />
          <Route path="/new" element={<Guarded min="reviewer"><NewRun /></Guarded>} />
          <Route path="/runs/:id" element={<Guarded min="viewer"><Run /></Guarded>} />
          <Route path="/bank-changes" element={<Guarded min="viewer"><BankChanges /></Guarded>} />
          <Route path="/bank-changes/:id" element={<Guarded min="viewer"><BankChangeDetail /></Guarded>} />
          <Route path="/models" element={<Guarded min="viewer"><Models /></Guarded>} />
          <Route path="/users" element={<Guarded min="admin"><Users /></Guarded>} />
          <Route path="/account" element={<Guarded min="viewer" allowVendor><Account /></Guarded>} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </main>
      <Footer />
    </div>
  )
}
