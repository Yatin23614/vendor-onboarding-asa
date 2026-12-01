// The procurement team's email address, from the server (VO_PROCUREMENT_CONTACT), asked for once per page load.
import { useEffect, useState } from 'react'
import { api } from '../api.js'

let pending = null

export function loadContact() {
  if (!pending) {
    pending = api.portalContact().then((r) => (typeof r?.email === 'string' ? r.email : null)).catch(() => {
      pending = null // try again next time
      return null
    })
  }
  return pending
}

export default function useContact() {
  const [email, setEmail] = useState(null)
  useEffect(() => {
    let alive = true
    loadContact().then((e) => alive && setEmail(e))
    return () => { alive = false }
  }, [])
  return email
}

export function ContactLine({ email, className = 'muted small' }) {
  if (!email) return null
  return <p className={className}>Procurement team: <a href={`mailto:${email}`}>{email}</a></p>
}
