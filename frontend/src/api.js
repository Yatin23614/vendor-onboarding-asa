async function request(path, options = {}) {
  const response = await fetch(path, options)
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    const detail = body?.detail
    throw new Error(typeof detail === 'string' ? detail : `Request failed (${response.status})`)
  }
  return body
}

export const api = {
  samples: () => request('/api/samples'),
  runs: () => request('/api/runs'),
  stats: () => request('/api/stats'),
  models: () => request('/api/models'),
  llm: () => request('/api/llm'),
  run: (id) => request(`/api/runs/${id}`),
  runSample: (name) => request(`/api/runs/sample/${name}`, { method: 'POST' }),
  submit: (formData) => request('/api/runs', { method: 'POST', body: formData }),
  resubmit: (id, formData) => request(`/api/runs/${id}/resubmit`, { method: 'POST', body: formData }),
  resubmitSample: (id) => request(`/api/runs/${id}/resubmit-sample`, { method: 'POST' }),
  review: (id, body) =>
    request(`/api/runs/${id}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
}

export const COUNTRIES = { IN: 'India', US: 'United States', GB: 'United Kingdom', DE: 'Germany' }

export const DOC_LABELS = {
  tax_certificate: 'Tax registration certificate',
  incorporation_certificate: 'Certificate of incorporation',
  bank_letter: 'Bank letter or cancelled cheque',
  insurance_certificate: 'Liability insurance certificate',
}

export function statusLabel(status, pendingKind) {
  if (status === 'pending') return pendingKind === 'internal_review' ? 'Waiting on review' : 'Waiting on vendor'
  return { approved: 'Approved', rejected: 'Rejected', running: 'Running', error: 'Process error' }[status] || status
}

export function when(iso) {
  if (!iso) return ''
  const date = new Date(iso)
  const today = new Date()
  const sameDay = date.toDateString() === today.toDateString()
  return sameDay
    ? date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
    : date.toLocaleDateString([], { day: 'numeric', month: 'short' })
}
