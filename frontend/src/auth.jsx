// Who is signed in, and the guards that keep a page behind a role.
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { Link, Navigate, useLocation } from 'react-router-dom'
import { api, onSignedOut, setCsrf } from './api.js'

// The staff ladder. A vendor is outside it: can(vendor, 'viewer') is false.
const RANK = { viewer: 1, reviewer: 2, admin: 3 }
export const isVendor = (user) => user?.role === 'vendor'
export const can = (user, minimum) => !!user && !isVendor(user) && (RANK[user.role] || 0) >= (RANK[minimum] || 99)

const AuthContext = createContext(null)
export const useAuth = () => useContext(AuthContext)

export function AuthProvider({ children }) {
  const [state, setState] = useState({ user: null, demo: false, signup: false, loading: true })

  const apply = useCallback((body) => {
    setCsrf(body?.csrf)
    setState((s) => ({ ...s, user: body?.user || null, demo: body ? !!body.demo : s.demo, loading: false }))
  }, [])

  // Only a 401 signs the person out (the api handler does that). A network blip or a 500 keeps the session.
  const check = useCallback(() => api.me().then(apply).catch(() => {
    setState((s) => (s.loading ? { ...s, loading: false } : s))
  }), [apply])

  useEffect(() => {
    onSignedOut(() => apply(null))
    check()
    api.demo().then((b) => setState((s) => ({ ...s, demo: !!b.demo, signup: b.signup !== false }))).catch(() => null)
    // A session can end while the tab sits in the background: look again when the person comes back.
    const onVisible = () => document.visibilityState === 'visible' && check()
    document.addEventListener('visibilitychange', onVisible)
    return () => document.removeEventListener('visibilitychange', onVisible)
  }, [apply, check])

  const value = useMemo(() => ({
    ...state,
    check,
    signIn: async (email, password) => {
      const body = await api.login(email, password)
      setCsrf(body.csrf)
      setState((s) => ({ ...s, user: body.user, loading: false }))
      return body.user
    },
    signUp: async (fields) => {
      const body = await api.signup(fields)
      setCsrf(body.csrf)
      setState((s) => ({ ...s, user: body.user, loading: false }))
      return body.user
    },
    signOut: async () => {
      await api.logout().catch(() => null)
      apply(null)
    },
    // The session already ended on the server (sign out everywhere): forget it here without asking again.
    forget: () => apply(null),
  }), [state, apply, check])

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

function Gate({ min, allowVendor, vendorOnly, children }) {
  const { user, loading } = useAuth()
  const location = useLocation()
  if (loading) return <p className="empty" role="status">Loading…</p>
  if (!user) {
    const next = encodeURIComponent(location.pathname + location.search)
    return <Navigate to={`/login?next=${next}`} replace />
  }
  // A password an admin set must be replaced first; the server refuses everything else until then.
  if (user.must_change_password && location.pathname !== '/account') return <Navigate to="/account" replace />
  if (isVendor(user)) {
    // A vendor only has the portal and their account; any staff page goes to the portal.
    return allowVendor || vendorOnly ? children : <Navigate to="/portal" replace />
  }
  if (vendorOnly || !can(user, min)) {
    return (
      <div className="page narrow">
        <section className="panel notice" role="alert">
          <h1>Your role can't open this page</h1>
          <p className="lede">Ask an admin if you need more access.</p>
          <Link className="button" to="/">Go to the dashboard</Link>
        </section>
      </div>
    )
  }
  return children
}

// A staff page: a vendor who opens it is sent to /portal.
export const RequireRole = ({ min, allowVendor = false, children }) => (
  <Gate min={min} allowVendor={allowVendor}>{children}</Gate>
)

// A portal page: staff who open it see the role panel.
export const RequireVendor = ({ children }) => <Gate vendorOnly>{children}</Gate>
