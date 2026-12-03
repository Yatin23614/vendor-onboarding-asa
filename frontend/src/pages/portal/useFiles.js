// The PDFs a vendor has chosen, kept in React state only (never in browser storage), checked as they are chosen.
//
// With `live: true` (the vendor portal) each accepted file also gets the live document check (ADR-0008): a quick,
// advisory look that never blocks sending. Its result and the vendor's "send it for review" choice live here, next
// to the file, and never in the form values, so drafts can't hold them. Checks run one at a time; a result for a
// file that was replaced or removed meanwhile is dropped.
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { announce, CHECK_TIMEOUT_MS, checkWithRetry, documentReviews as reviewsFor, pause, readAnswer } from './docCheck.js'
import { fileProblem } from './steps.js'

export default function useFiles({ live = false, country = null } = {}) {
  const countryRef = useRef(country)  // the vendor's country of registration: the check reads its document names
  countryRef.current = country
  const [files, setFiles] = useState({})
  const [fileErrors, setFileErrors] = useState({})
  const [checks, setChecks] = useState({})    // doc -> {state: checking | done | unavailable, status, reasons}
  const [reviews, setReviews] = useState({})  // doc -> {note} when the vendor asked a person to look
  const [announcement, setAnnouncement] = useState('')
  const generation = useRef({})
  const queue = useRef(Promise.resolve())
  const controllers = useRef({})  // doc -> AbortController of its check, waiting or running
  // Leaving the page stops every check still waiting or running.
  useEffect(() => () => { for (const c of Object.values(controllers.current)) c.abort() }, [])

  const forget = (doc) => {
    generation.current[doc] = (generation.current[doc] || 0) + 1
    controllers.current[doc]?.abort()  // a replaced or removed file stops its check (the server stops it too)
    delete controllers.current[doc]
    setChecks((c) => { if (!c[doc]) return c; const next = { ...c }; delete next[doc]; return next })
    setReviews((r) => { if (!r[doc]) return r; const next = { ...r }; delete next[doc]; return next })
  }

  const startCheck = (doc, file) => {
    const mine = (generation.current[doc] || 0) + 1
    generation.current[doc] = mine
    const controller = new AbortController()
    controllers.current[doc] = controller
    setChecks((c) => ({ ...c, [doc]: { state: 'checking' } }))
    setAnnouncement('')
    const run = async () => {
      if (generation.current[doc] !== mine || controller.signal.aborted) return  // replaced or removed while it waited
      // A hung check gives up after CHECK_TIMEOUT_MS, so it can't hold up the files queued behind it.
      const timer = setTimeout(() => controller.abort(), CHECK_TIMEOUT_MS)
      let result
      try {
        result = readAnswer(await checkWithRetry((signal) => api.portalCheckDocument(doc, file, signal, countryRef.current), controller.signal, pause))
      } catch {
        result = { state: 'unavailable' }  // a 429, a failed request or a timeout: a quiet note, never an error
      } finally {
        clearTimeout(timer)
        if (controllers.current[doc] === controller) delete controllers.current[doc]
      }
      if (generation.current[doc] !== mine) return
      setChecks((c) => ({ ...c, [doc]: result }))
      setAnnouncement(announce(doc, result, countryRef.current))
    }
    queue.current = queue.current.then(run, run)
  }

  const choose = useCallback((doc, event) => {
    const file = event.target.files?.[0]
    if (!file) return
    const problem = fileProblem(file)
    forget(doc)
    if (problem) {
      event.target.value = ''
      setFiles((f) => { const next = { ...f }; delete next[doc]; return next })
      setFileErrors((e) => ({ ...e, [doc]: problem }))
    } else {
      setFiles((f) => ({ ...f, [doc]: file }))
      setFileErrors((e) => { const next = { ...e }; delete next[doc]; return next })
      if (live) startCheck(doc, file)
    }
  }, [live])

  const remove = useCallback((doc) => {
    forget(doc)
    setFiles((f) => { const next = { ...f }; delete next[doc]; return next })
    setFileErrors((e) => { const next = { ...e }; delete next[doc]; return next })
  }, [])

  // A new country: every file, check and review goes (its documents are different).
  const clearAll = useCallback(() => {
    for (const doc of Object.keys(generation.current)) forget(doc)
    for (const c of Object.values(controllers.current)) c.abort()
    controllers.current = {}
    setFiles({})
    setFileErrors({})
    setChecks({})
    setReviews({})
    setAnnouncement('')
  }, [])

  const askReview = useCallback((doc) => setReviews((r) => ({ ...r, [doc]: { note: '' } })), [])
  const undoReview = useCallback((doc) => setReviews((r) => { const next = { ...r }; delete next[doc]; return next }), [])
  const setNote = useCallback((doc, note) => setReviews((r) => (r[doc] ? { ...r, [doc]: { note } } : r)), [])

  const documentReviews = () => reviewsFor(reviews, files)

  return {
    files, fileErrors, choose, remove, clearAll,
    clearError: (doc) => setFileErrors((e) => { const n = { ...e }; delete n[doc]; return n }),
    checks, reviews, askReview, undoReview, setNote, documentReviews, announcement,
  }
}
