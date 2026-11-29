import { NavLink, Route, Routes } from 'react-router-dom'
import Dashboard from './pages/Dashboard.jsx'
import Models from './pages/Models.jsx'
import NewRun from './pages/NewRun.jsx'
import Run from './pages/Run.jsx'

export default function App() {
  return (
    <div className="shell">
      <header className="topbar">
        <NavLink to="/" className="wordmark">
          <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">
            <rect x="3" y="3" width="18" height="18" rx="4" fill="none" stroke="currentColor" strokeWidth="2" />
            <path d="M7.5 12.5l3 3 6-7" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <span className="wordmark-text">Vendor onboarding</span>
        </NavLink>
        <nav className="nav">
          <NavLink to="/" end>Dashboard</NavLink>
          <NavLink to="/models">Models</NavLink>
          <NavLink to="/new" className="nav-cta">New submission</NavLink>
        </nav>
      </header>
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
