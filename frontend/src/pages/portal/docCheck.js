// Pure helpers for the live document check (ADR-0008), kept apart from React so unit_portal.mjs can test them.
import { DOC_LABELS } from '../../api.js'
import { docLabel } from '../../countries.js'

export const CHECK_WORDS = {
  ok: 'Looks fine.',
  needs_attention: 'This file may need a second look.',
  could_not_read: "We couldn't read this file.",
}
export const UNAVAILABLE = "We couldn't check this file right now. You can still send it: we check every file when you send."
export const MAX_NOTE = 300

// A server answer as the page keeps it. Anything unexpected is "unavailable": a quiet note, never a blocker.
export function readAnswer(body) {
  if (!body || !CHECK_WORDS[body.status] || !Array.isArray(body.reasons)) return { state: 'unavailable' }
  const reasons = body.reasons.filter((r) => r && typeof r.text === 'string').map((r) => ({ code: String(r.code || ''), text: r.text }))
  return { state: 'done', status: body.status, reasons }
}

// What the narrow aria-live region says when a result arrives.
export function announce(doc, check, country) {
  const words = check.state === 'done' ? CHECK_WORDS[check.status] : UNAVAILABLE
  const reasons = check.state === 'done' ? check.reasons.map((r) => r.text).join(' ') : ''
  return `${country ? docLabel(country, doc) : DOC_LABELS[doc]}: ${words} ${reasons}`.trim()
}

export const needsLook = (check) => check?.state === 'done' && check.status !== 'ok'
export const CHECK_TIMEOUT_MS = 30000  // longer than the server's own limit (a slot wait, then a 20 s check)
export const BUSY_RETRIES = 2          // a 429 right after a replaced file: the server is still ending the old check
export const BUSY_PAUSE_MS = 1500

// One check, with a short retry on 429 ("busy"): a check the vendor just replaced keeps its server slot for a moment.
// Stops at once when `signal` aborts. `send(signal)` makes the request; `pause(ms, signal)` waits.
export async function checkWithRetry(send, signal, pause) {
  for (let attempt = 0; ; attempt++) {
    try {
      return await send(signal)
    } catch (e) {
      if (e?.status !== 429 || attempt >= BUSY_RETRIES || signal?.aborted) throw e
      await pause(BUSY_PAUSE_MS, signal)
    }
  }
}

export const pause = (ms, signal) => new Promise((resolve, reject) => {
  const timer = setTimeout(resolve, ms)
  signal?.addEventListener('abort', () => { clearTimeout(timer); reject(new Error('aborted')) }, { once: true })
})

// The `document_reviews` part of a submission: attached files the vendor asked a person to look at.
export function documentReviews(reviews, files) {
  const out = {}
  for (const [doc, value] of Object.entries(reviews || {})) {
    if (!files?.[doc] || !DOC_LABELS[doc]) continue
    const text = String(value?.note || '').trim().replace(/\s+/g, ' ').slice(0, MAX_NOTE)
    out[doc] = text ? { review_requested: true, note: text } : { review_requested: true }
  }
  return out
}

// A correction's withdrawals: `{review_requested: false}` for each earlier request the vendor withdrew on a file they
// keep. (A new file in that slot drops the old request by itself on the server.)
export function withdrawals(requested, withdrawn, files) {
  const out = {}
  for (const doc of requested || []) if (DOC_LABELS[doc] && withdrawn?.[doc] && !files?.[doc]) out[doc] = { review_requested: false }
  return out
}

// The "Check and send" list: each attached document whose check found something (and what the vendor chose), or
// whose check is still running or couldn't run. Sending is never blocked: every file is checked again on Send.
export function attentionList(files, checks, reviews, country) {
  const out = []
  for (const doc of Object.keys(DOC_LABELS)) {
    const check = checks?.[doc]
    if (!files?.[doc] || !check) continue
    const base = { doc, label: country ? docLabel(country, doc) : DOC_LABELS[doc] }
    if (check.state === 'checking') {
      out.push({ ...base, reasons: [], pending: true, choice: 'Still being checked. You can wait, or send now: we check every file when you send.' })
    } else if (check.state === 'unavailable') {
      out.push({ ...base, reasons: [], pending: true, choice: "We couldn't check it here. We check every file when you send." })
    } else if (needsLook(check)) {
      out.push({ ...base, reasons: check.reasons.map((r) => r.text), pending: false,
        choice: reviews?.[doc] ? 'You asked a person to check it.' : 'You kept this file. We check it again when you send.' })
    }
  }
  return out
}
