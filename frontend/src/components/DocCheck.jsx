// The live document check's result, right under a file input (ADR-0008). Advisory only: it never blocks Next or
// Send. Flat content (no glass, ADR-0004). The result is announced by the page's one narrow aria-live region, not
// here, so a screen reader hears each result once.
import { useEffect, useRef } from 'react'
import { CHECK_WORDS, MAX_NOTE, UNAVAILABLE } from '../pages/portal/docCheck.js'

export const checkId = (doc) => `f-${doc}-check`

export default function DocCheck({ doc, check, review, onAskReview, onUndo, onNote }) {
  const undo = useRef(null)
  const ask = useRef(null)
  const moved = useRef(null)  // where focus goes after the vendor's own choice (never on a result arriving)
  useEffect(() => {
    if (moved.current === 'undo') undo.current?.focus()
    if (moved.current === 'ask') ask.current?.focus()
    moved.current = null
  }, [review])

  if (!check) return null
  const id = checkId(doc)
  if (check.state === 'checking') {
    return <p className="doc-check doc-check-line" id={id}><span className="doc-check-spin" aria-hidden="true" />Checking your document...</p>
  }
  if (check.state === 'unavailable') return <p className="doc-check field-hint" id={id}>{UNAVAILABLE}</p>
  if (check.status === 'ok') {
    return <p className="doc-check doc-check-line doc-check-ok" id={id}><span aria-hidden="true">✓</span>{CHECK_WORDS.ok}</p>
  }

  const replace = () => {
    const input = document.getElementById(`f-${doc}`)
    input?.focus()
    input?.click()
  }
  return (
    <div className="doc-check doc-check-box" id={id}>
      <p className="doc-check-title">{CHECK_WORDS[check.status]}</p>
      {check.reasons.length > 0 && <ul className="doc-check-reasons">{check.reasons.map((r) => <li key={r.code || r.text}>{r.text}</li>)}</ul>}
      {review ? (
        <div className="doc-check-chosen">
          <p className="doc-check-line">
            <span className="chip chip-review">A person will check this document</span>
            <button type="button" className="link" ref={undo} onClick={() => { moved.current = 'ask'; onUndo() }}>
              Undo<span className="sr-only"> asking a person to check it</span>
            </button>
          </p>
          <label className="doc-check-note">
            <span>Anything we should know? (optional)</span>
            <textarea rows={2} maxLength={MAX_NOTE} value={review.note} onChange={(e) => onNote(e.target.value)} />
          </label>
        </div>
      ) : (
        <div className="doc-check-actions">
          <button type="button" className="button" onClick={replace}>Upload a different file</button>
          <button type="button" className="button" ref={ask} onClick={() => { moved.current = 'undo'; onAskReview() }}>
            {check.status === 'could_not_read' ? 'Send for review anyway' : 'This is correct, send it for review'}
          </button>
        </div>
      )}
      <p className="field-hint">You can still go on. We check every file again when you send.</p>
    </div>
  )
}
