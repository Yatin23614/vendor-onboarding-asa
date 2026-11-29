import { NavLink, Route, Routes } from 'react-router-dom'
import Dashboard from './pages/Dashboard.jsx'
import Models from './pages/Models.jsx'
import NewRun from './pages/NewRun.jsx'
import Run from './pages/Run.jsx'

const LINKS = [
  { to: '/', label: 'Dashboard', end: true,
    icon: <path d="M4 13h6V4H4zm10 7h6v-9h-6zM4 20h6v-4H4zm10-11h6V4h-6z" /> },
  { to: '/models', label: 'Models',
    icon: <path d="M12 3l8 4.5v9L12 21l-8-4.5v-9zm0 0v18M4 7.5l8 4.5 8-4.5" /> },
  { to: '/new', label: 'New submission', cta: true,
    icon: <path d="M12 5v14M5 12h14" /> },
]

function Links({ icons }) {
  return LINKS.map((l) => (
    <NavLink key={l.to} to={l.to} end={l.end} className={l.cta ? 'nav-cta' : undefined}>
      {icons && (
        <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" fill="none" stroke="currentColor"
             strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">{l.icon}</svg>
      )}
      <span>{icons && l.cta ? 'New' : l.label}</span>
    </NavLink>
  ))
}

export default function App() {
  return (
    <div className="shell">
      <header className="topbar glass">
        <NavLink to="/" className="wordmark">
          <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">
            <rect x="3" y="3" width="18" height="18" rx="6" fill="none" stroke="currentColor" strokeWidth="2" />
            <path d="M7.5 12.5l3 3 6-7" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <span className="wordmark-text">Vendor onboarding</span>
        </NavLink>
        <nav className="nav nav-top" aria-label="Main"><Links /></nav>
      </header>
      <nav className="nav nav-tabs glass" aria-label="Main"><Links icons /></nav>
      <main>
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/new" element={<NewRun />} />
          <Route path="/runs/:id" element={<Run />} />
          <Route path="/models" element={<Models />} />
          <Route path="*" element={<p className="empty">This page doesn't exist. Go back to the dashboard.</p>} />
        </Routes>
      </main>
    </div>
  )
}
