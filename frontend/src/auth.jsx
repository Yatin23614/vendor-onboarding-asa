// Who is signed in, and the guards that keep a page behind a role.
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { Link, Navigate, useLocation } from 'react-router-dom'
import { api, onSignedOut, setCsrf } from './api.js'

const RANK = { viewer: 1, reviewer: 2, admin: 3 }
export const can = (user, minimum) => !!user && (RANK[user.role] || 0) >= (RANK[minimum] || 99)

const AuthContext = createContext(null)
export const useAuth = () => useContext(AuthContext)

export function AuthProvider({ children }) {
  const [state, setState] = useState({ user: null, demo: false, loading: true })

  const apply = useCallback((body) => {
    setCsrf(body?.csrf)
    setState((s) => ({ user: body?.user || null, demo: body ? !!body.demo : s.demo, loading: false }))
  }, [])

  // Only a 401 signs the person out (the api handler does that). A network blip or a 500 keeps the session.
  const check = useCallback(() => api.me().then(apply).catch(() => {
    setState((s) => (s.loading ? { ...s, loading: false } : s))
  }), [apply])

  useEffect(() => {
    onSignedOut(() => apply(null))
    check()
    api.demo().then((b) => setState((s) => ({ ...s, demo: !!b.demo }))).catch(() => null)
    // A session can end while the tab sits in the background: look again when the person comes back.
    const onVisible = () => document.visibilityState === 'visible' && check()
    document.addEventListener('visibilitychange', onVisible)
    return () => document.removeEventListener('visibilitychange', onVisible)
  }, [apply, check])

  const value = useMemo(() => ({
    ...state,
    signIn: async (email, password) => {
      const body = await api.login(email, password)
      setCsrf(body.csrf)
      setState((s) => ({ ...s, user: body.user, loading: false }))
      return body.user
    },
    signOut: async () => {
      await api.logout().catch(() => null)
      apply(null)
    },
  }), [state, apply])

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function RequireRole({ min, children }) {
  const { user, loading } = useAuth()
  const location = useLocation()
  if (loading) return <p className="empty" role="status">Loading…</p>
  if (!user) {
    const next = encodeURIComponent(location.pathname + location.search)
    return <Navigate to={`/login?next=${next}`} replace />
  }
  if (!can(user, min)) {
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
