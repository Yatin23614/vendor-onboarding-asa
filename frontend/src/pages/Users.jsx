// Admin only: see everyone, change a role, switch an account off, set a temporary password, add a person.
import { useCallback, useEffect, useState } from 'react'
import { api } from '../api.js'
import { useAuth } from '../auth.jsx'
import useTitle from '../useTitle.js'

const ROLES = [['viewer', 'Viewer'], ['reviewer', 'Reviewer'], ['admin', 'Admin']]
const VENDOR = [['vendor', 'Vendor']]

function seen(iso) {
  if (!iso) return 'Never'
  return new Date(iso).toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}

function UserRow({ u, onChanged }) {
  const { user: me, check } = useAuth()
  const [error, setError] = useState(null)
  const [note, setNote] = useState(null)
  const [busy, setBusy] = useState(false)
  const [setting, setSetting] = useState(false)
  const [password, setPassword] = useState('')
  const [passwordError, setPasswordError] = useState(null)
  const [unlocked, setUnlocked] = useState(false)

  // The select and box are controlled by the server's copy, so a refused change snaps back by itself.
  async function change(body) {
    setBusy(true); setError(null); setNote(null)
    try {
      const after = await api.updateUser(u.id, body)
      // Your own row: refresh who you are first. If you are no longer an active admin, this page closes.
      if (u.id === me?.id) {
        await check()
        if (after.role !== 'admin' || !after.active) return
      }
      await onChanged()
    } catch (e) { setError(e.message) }
    setBusy(false)
  }

  // Too many failed sign-ins lock an email for 15 minutes; an admin can let them in now (audited).
  async function unlock() {
    setBusy(true); setError(null); setNote(null)
    try {
      await api.unlockUser(u.id)
      setUnlocked(true)
      await onChanged()
    } catch (e) { setError(e.message) }
    setBusy(false)
  }

  async function savePassword(event) {
    event.preventDefault()
    setBusy(true); setPasswordError(null)
    try {
      await api.setUserPassword(u.id, password)
      setSetting(false); setPassword(''); setNote('Temporary password set')
    } catch (e) { setPasswordError(e.message) }
    setBusy(false)
  }

  return (
    <tr className={u.active ? undefined : 'inactive'}>
      <td data-label="Person">
        <span className="vendor-name">{u.name}{u.id === me?.id && <span className="muted"> (you)</span>}</span>
        <span className="sub">{u.email}</span>
        {u.role === 'vendor' && u.company_name && <span className="sub">{u.company_name}</span>}
      </td>
      <td data-label="Role">
        <select aria-label={`Role for ${u.email}`} value={u.role} disabled={busy || u.role === 'vendor'}
                onChange={(e) => change({ role: e.target.value })}>
          {(u.role === 'vendor' ? VENDOR : ROLES).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
      </td>
      <td data-label="Active">
        <label className="check-row">
          <input type="checkbox" aria-label={`Active for ${u.email}`} checked={u.active} disabled={busy}
                 onChange={(e) => change({ active: e.target.checked })} />
          <span>{u.active ? 'Active' : 'Switched off'}</span>
        </label>
      </td>
      <td data-label="Last sign-in" className="muted">{seen(u.last_sign_in)}</td>
      <td data-label="Password" className="user-actions">
        {setting ? (
          <form className="inline-form" onSubmit={savePassword}>
            <label>
              <span>New temporary password<span className="sr-only"> for {u.email}</span></span>
              <input type="password" autoComplete="new-password" required minLength={12} value={password}
                     onChange={(e) => setPassword(e.target.value)} />
            </label>
            <div className="inline-buttons">
              <button className="button primary" type="submit" disabled={busy}>Save password<span className="sr-only"> for {u.email}</span></button>
              <button className="button" type="button" onClick={() => { setSetting(false); setPassword(''); setPasswordError(null) }}>Cancel</button>
            </div>
            {passwordError && <p className="error" role="alert">{passwordError}</p>}
          </form>
        ) : (
          <button className="button" type="button" onClick={() => { setSetting(true); setNote(null) }}>
            Set temporary password<span className="sr-only"> for {u.email}</span>
          </button>
        )}
        {u.locked && (
          <button className="button" type="button" disabled={busy} onClick={unlock}
                  aria-label={`Unlock sign-in for ${u.email}`}>Unlock sign-in</button>
        )}
        {unlocked && !u.locked && <p className="ok-note small" role="status">Unlocked. They can sign in again now.</p>}
        {error && <p className="error" role="alert">{error}</p>}
        {note && <p className="ok-note small" role="status">{note}. Their other sessions have ended.</p>}
      </td>
    </tr>
  )
}

function AddUser({ onAdded }) {
  const [form, setForm] = useState({ name: '', email: '', role: 'viewer', password: '' })
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value })

  async function submit(event) {
    event.preventDefault()
    setBusy(true); setError(null)
    try {
      await api.addUser(form)
      setForm({ name: '', email: '', role: 'viewer', password: '' })
      await onAdded()
    } catch (e) { setError(e.message) }
    setBusy(false)
  }

  return (
    <form className="panel add-user" onSubmit={submit} noValidate>
      <h2>Add user</h2>
      <p className="muted small">Give them a temporary password. They can change it on their account page.</p>
      <div className="add-grid">
        <label><span>Name</span><input value={form.name} onChange={set('name')} autoComplete="off" required /></label>
        <label><span>Email</span><input type="email" value={form.email} onChange={set('email')} autoComplete="off" required /></label>
        <label><span>Role</span>
          <select aria-label="Role" value={form.role} onChange={set('role')}>
            {ROLES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </label>
        <label><span>Temporary password</span>
          <input type="password" value={form.password} onChange={set('password')} autoComplete="new-password" required />
        </label>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      <button className="button primary" type="submit" disabled={busy}>Add user</button>
    </form>
  )
}

export default function Users() {
  useTitle('Users')
  const [users, setUsers] = useState(null)
  const [error, setError] = useState(null)
  const load = useCallback(() => api.users().then((list) => { setUsers(list); setError(null) })
    .catch((e) => setError(e.message)), [])
  useEffect(() => { load() }, [load])

  return (
    <div className="page narrow">
      <h1>Users</h1>
      <p className="lede">Who can sign in, and what they can do. Viewers read, reviewers also submit and decide, admins also manage people.</p>
      {error && <p className="error" role="alert">{error}</p>}
      {!users && !error && <p className="empty" role="status">Loading…</p>}
      {users && (
        <section className="runs users-table" aria-label="All users">
          <table>
            <thead><tr><th>Person</th><th>Role</th><th>Active</th><th>Last sign-in</th><th>Password</th></tr></thead>
            <tbody>{users.map((u) => <UserRow key={u.id} u={u} onChanged={load} />)}</tbody>
          </table>
        </section>
      )}
      <AddUser onAdded={load} />
    </div>
  )
}
