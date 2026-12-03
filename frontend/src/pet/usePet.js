// Pip's brain: what it says and how it feels. It never decides anything about the submission; the hint text
// comes from the server exactly as sent. Nothing is stored in the browser but the minimised flag.
import { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'
import { faceMood, MOODS } from './mood.js'
export { MOODS } from './mood.js'

export const REST = 'Pip is having a rest.'
export const OFFLINE = "I can't reach the help desk right now."
export const LOOKING = 'Let me look that up.'
export const FOUND = 'Here is what I found.'
const DEBOUNCE_MS = 600
const REST_MS = 60 * 1000
const FLAG = 'pip-minimised'

function readFlag() {
  try { return localStorage.getItem(FLAG) === '1' } catch { return false }
}
function writeFlag(on) {
  try { if (on) localStorage.setItem(FLAG, '1'); else localStorage.removeItem(FLAG) } catch { /* private mode */ }
}

// `step`: the current step id (sent with a question), or null. `intro`: the one line said when it opens.
// `payload`: the body for POST /api/pet/hint, or null where Pip gives no hints (the review step, the status page).
export default function usePet({ step, intro, payload, validationProblem = null }) {
  const [mood, setMood] = useState('idle')
  const [say, setSay] = useState(intro)
  const [busy, setBusy] = useState(false)
  const [log, setLog] = useState([])
  const [minimised, setMinimisedState] = useState(readFlag)
  const restUntil = useRef(0)
  const asking = useRef(false)
  const seen = useRef(null)
  const key = payload ? JSON.stringify(payload) : null
  const keyNow = useRef(key)
  keyNow.current = key

  // A new step (or page): say its intro in the same render, so the bubble never lags the heading.
  const [shownIntro, setShownIntro] = useState(intro)
  if (shownIntro !== intro) {
    setShownIntro(intro)
    setMood(asking.current ? 'thinking' : 'idle')
    if (!asking.current) setSay(intro)
  }
  // and start watching from what the form holds now
  useEffect(() => { seen.current = keyNow.current }, [step, intro])

  // 600 ms after the form last changed, ask the server what it sees. A newer change cancels an older request.
  useEffect(() => {
    if (!key || key === seen.current) return undefined
    seen.current = key
    if (Date.now() < restUntil.current) return undefined
    const ctl = new AbortController()
    const timer = setTimeout(async () => {
      try {
        const r = await api.petHint(payload, ctl.signal)
        if (ctl.signal.aborted || asking.current) return
        if (r.hints.length) { setMood('idle'); setSay(r.hints[0].text) }
        else if (r.mood === 'happy') { setMood('happy'); setSay('Looks good.') }
        else { setMood('idle'); setSay(intro) }
      } catch (e) {
        if (ctl.signal.aborted || asking.current) return
        if (e.status === 429) { restUntil.current = Date.now() + REST_MS; setMood('idle'); setSay(REST) }
        else if (!e.status) { setMood('idle'); setSay(OFFLINE) }
      }
    }, DEBOUNCE_MS)
    return () => { clearTimeout(timer); ctl.abort() }
  }, [key])

  async function ask(question) {
    const q = question.trim().slice(0, 500)
    if (!q || asking.current) return
    asking.current = true
    setBusy(true)
    setMood('thinking')
    setSay(LOOKING)
    try {
      const r = await api.petAsk(q, step)
      // used "none": the fixed "ask the procurement team" answers; the page adds the team's address below them
      setLog((l) => [...l, { id: l.length, q, a: String(r.answer ?? ''), sources: Array.isArray(r.sources) ? r.sources : [], contact: r.used === 'none' }])
      setMood(MOODS.includes(r.mood) ? r.mood : 'happy')
      setSay(FOUND)
    } catch (e) {
      setMood('idle')
      if (e.status === 429) { restUntil.current = Date.now() + REST_MS; setSay(REST) }
      else setSay(e.status ? e.message : OFFLINE)
    } finally {
      asking.current = false
      setBusy(false)
    }
  }

  const setMinimised = (on) => { writeFlag(on); setMinimisedState(on) }
  return { mood: faceMood(mood, validationProblem), say: validationProblem && !busy ? validationProblem : say,
    busy, log, minimised, setMinimised, ask }
}
