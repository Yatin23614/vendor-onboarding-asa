// Pure helpers for the live document check (ADR-0008), kept apart from React so unit_portal.mjs can test them.
import { DOC_LABELS } from '../../api.js'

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
export function announce(doc, check) {
  const words = check.state === 'done' ? CHECK_WORDS[check.status] : UNAVAILABLE
  const reasons = check.state === 'done' ? check.reasons.map((r) => r.text).join(' ') : ''
  return `${DOC_LABELS[doc]}: ${words} ${reasons}`.trim()
}

export const needsLook = (check) => check?.state === 'done' && check.status !== 'ok'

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

// The "Check and send" list: each attached document whose check found something, and what the vendor chose.
export function attentionList(files, checks, reviews) {
  return Object.keys(DOC_LABELS).filter((doc) => files?.[doc] && needsLook(checks?.[doc])).map((doc) => ({
    doc, label: DOC_LABELS[doc], reasons: checks[doc].reasons.map((r) => r.text),
    choice: reviews?.[doc] ? 'You asked a person to check it.' : 'You kept this file. We check it again when you send.',
  }))
}
