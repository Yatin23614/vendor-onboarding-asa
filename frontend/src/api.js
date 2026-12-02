let csrf = null
let signedOutHandler = null

export function setCsrf(token) { csrf = token || null }
export function onSignedOut(fn) { signedOutHandler = fn }

// Our own errors send a string. FastAPI validation sends a list of {msg}; show those as one sentence.
function readable(detail) {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const parts = detail.map((d) => String(d?.msg || '').replace(/^Value error, /, '')).filter(Boolean)
    return parts.length ? parts.join('. ') : ''
  }
  return ''
}

// When a refusal arrives without our JSON body (a proxy answered, for example), say it plainly anyway.
const FALLBACK = {
  413: 'That upload is too large. Each PDF can be up to 10 MB.',
  429: 'You have sent a lot today. Try again tomorrow, or wait for your earlier submissions to finish.',
}

export async function request(path, options = {}) {
  const method = (options.method || 'GET').toUpperCase()
  const headers = { ...(options.headers || {}) }
  if (method !== 'GET' && csrf) headers['X-CSRF-Token'] = csrf
  const response = await fetch(path, { ...options, headers, credentials: 'same-origin' })
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    if (response.status === 401 && signedOutHandler) signedOutHandler()
    const detail = body?.detail
    const error = new Error(readable(detail) || FALLBACK[response.status] || `Request failed (${response.status})`)
    error.status = response.status
    throw error
  }
  return body
}

const json = (body) => ({ headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

export const api = {
  demo: () => request('/api/auth/demo'),
  me: () => request('/api/auth/me'),
  login: (email, password) => request('/api/auth/login', { method: 'POST', ...json({ email, password }) }),
  signup: (body) => request('/api/auth/signup', { method: 'POST', ...json(body) }),
  logout: () => request('/api/auth/logout', { method: 'POST' }),
  logoutAll: () => request('/api/auth/logout-all', { method: 'POST' }),
  users: () => request('/api/users'),
  addUser: (body) => request('/api/users', { method: 'POST', ...json(body) }),
  updateUser: (id, body) => request(`/api/users/${id}`, { method: 'PATCH', ...json(body) }),
  setUserPassword: (id, password) => request(`/api/users/${id}/password`, { method: 'POST', ...json({ password }) }),
  unlockUser: (id) => request(`/api/users/${id}/unlock`, { method: 'POST' }),
  changePassword: (current, next) => request('/api/account/password', { method: 'POST', ...json({ current, new: next }) }),
  signIns: () => request('/api/account/sign-ins'),
  samples: () => request('/api/samples'),
  runs: () => request('/api/runs'),
  stats: () => request('/api/stats'),
  myDashboard: () => request('/api/me/dashboard'),
  models: () => request('/api/models'),
  llm: () => request('/api/llm'),
  verifiers: () => request('/api/verifiers'),
  run: (id) => request(`/api/runs/${id}`),
  runSample: (name) => request(`/api/runs/sample/${name}`, { method: 'POST' }),
  submit: (formData) => request('/api/runs', { method: 'POST', body: formData }),
  resubmit: (id, formData) => request(`/api/runs/${id}/resubmit`, { method: 'POST', body: formData }),
  portalRuns: () => request('/api/portal/runs'),
  portalRun: (id) => request(`/api/portal/runs/${id}`),
  portalContact: () => request('/api/portal/contact'),
  portalSubmit: (formData) => request('/api/portal/runs', { method: 'POST', body: formData }),
  portalResubmit: (id, formData) => request(`/api/portal/runs/${id}/resubmit`, { method: 'POST', body: formData }),
  portalCheckDocument: (docType, file, signal) => {
    const body = new FormData()
    body.append('doc_type', docType)
    body.append('file', file)
    return request('/api/portal/documents/check', { method: 'POST', body, signal })
  },
  portalDraft: () => request('/api/portal/draft'),
  portalDraftSaved: () => request('/api/portal/draft-saved'),
  portalSaveDraft: (data, base) => request('/api/portal/draft', { method: 'PUT', ...json({ data, base_updated_at: base }) }),
  portalDeleteDraft: () => request('/api/portal/draft', { method: 'DELETE' }),
  reminders: () => request('/api/reminders/upcoming'),
  portalNotices: () => request('/api/portal/notices'),
  portalBankRecord: () => request('/api/portal/bank-record'),
  portalIfsc: (code, signal) => request(`/api/portal/ifsc/${encodeURIComponent(code)}`, { signal }),
  staffIfsc: (code, signal) => request(`/api/ifsc/${encodeURIComponent(code)}`, { signal }),
  portalBankChanges: () => request('/api/portal/bank-changes'),
  portalBankChange: (id) => request(`/api/portal/bank-changes/${encodeURIComponent(id)}`),
  portalSendBankChange: (formData) => request('/api/portal/bank-changes', { method: 'POST', body: formData }),
  vendors: () => request('/api/vendors'),
  bankChanges: (status) => request(`/api/bank-changes${status ? `?status=${encodeURIComponent(status)}` : ''}`),
  bankChange: (id) => request(`/api/bank-changes/${encodeURIComponent(id)}`),
  approveBankChange: (id, note, extra = {}) => request(`/api/bank-changes/${encodeURIComponent(id)}/approve`, { method: 'POST', ...json({ called_vendor: true, note, ...extra }) }),
  confirmBankChange: (id) => request(`/api/bank-changes/${encodeURIComponent(id)}/confirm`, { method: 'POST' }),
  rejectBankChange: (id, note) => request(`/api/bank-changes/${encodeURIComponent(id)}/reject`, { method: 'POST', ...json({ note }) }),
  petHint: (body, signal) => request('/api/pet/hint', { method: 'POST', signal, ...json(body) }),
  petAsk: (question, step) => request('/api/pet/ask', { method: 'POST', ...json({ question, step }) }),
  resubmitSample: (id) => request(`/api/runs/${id}/resubmit-sample`, { method: 'POST' }),
  review: (id, body) =>
    request(`/api/runs/${id}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
}

// New vendors are Indian (ADR-0009); the other names are for showing runs and vendors stored before that.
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

// "3 h" style length of time since a moment, for "waiting 3 h".
export function waited(iso) {
  if (!iso) return ''
  const mins = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000))
  if (mins < 60) return `${mins} min`
  const hours = Math.round(mins / 60)
  if (hours < 48) return `${hours} h`
  return `${Math.round(hours / 24)} days`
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
