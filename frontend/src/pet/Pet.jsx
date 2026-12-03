// Pip, the helper pet. Three parts: the pet itself (a glass control button), a solid speech bubble, and a
// solid chat panel. Pip only guides: it never approves or rejects anything.
//
// On a phone (600px or less) the bubble is not drawn over the page at all: it would cover the form's fields and
// buttons. Pip's line is still read out (a live region), the pet shows a dot when it has something new, and the
// line is the first thing in the chat panel when the vendor taps Pip.
import { useEffect, useRef, useState } from 'react'
import PipFace from './PipFace.jsx'
import usePet from './usePet.js'
import useContact, { ContactLine } from '../components/contact.jsx'

const NARROW = '(max-width: 600px)'

function useNarrow() {
  const query = () => typeof window !== 'undefined' && window.matchMedia?.(NARROW).matches
  const [narrow, setNarrow] = useState(query)
  useEffect(() => {
    const list = window.matchMedia?.(NARROW)
    if (!list) return undefined
    const change = () => setNarrow(list.matches)
    list.addEventListener('change', change)
    return () => list.removeEventListener('change', change)
  }, [])
  return !!narrow
}

export default function Pet({ step, intro, payload, validationProblem = null }) {
  const { mood, say, busy, log, minimised, setMinimised, ask } = usePet({ step, intro, payload, validationProblem })
  const narrow = useNarrow()
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  const [readSay, setReadSay] = useState(say)  // the last line the vendor saw (phone: in the chat panel)
  const button = useRef(null)
  const input = useRef(null)
  const bottom = useRef(null)
  const toggled = useRef(false)
  const contact = useContact()

  useEffect(() => { if (open) input.current?.focus() }, [open])
  useEffect(() => { if (open) setReadSay(say) }, [open, say])
  // Minimise and restore swap the button for a new one: keep the keyboard focus on it (not on page load).
  useEffect(() => {
    if (toggled.current) button.current?.focus()
    toggled.current = false
  }, [minimised])
  const toggle = (on) => { toggled.current = true; setOpen(false); setMinimised(on) }
  useEffect(() => { bottom.current?.scrollIntoView?.({ block: 'nearest' }) }, [log.length])

  const close = () => { setOpen(false); button.current?.focus() }
  // Escape closes the chat wherever the focus is, and the focus goes back to Pip's button.
  useEffect(() => {
    if (!open) return undefined
    const esc = (e) => {
      if (e.key !== 'Escape' || e.defaultPrevented) return
      e.preventDefault()
      setOpen(false)
      button.current?.focus()
    }
    document.addEventListener('keydown', esc)
    return () => document.removeEventListener('keydown', esc)
  }, [open])

  function submit(e) {
    e.preventDefault()
    if (!text.trim() || busy) return
    ask(text)
    setText('')
  }

  if (minimised) {
    return (
      <div className="pet minimised" data-mood={mood}>
        <button ref={button} type="button" className="pet-button glass" aria-label="Show Pip" onClick={() => toggle(false)}>
          <PipFace mood={mood} size={34} />
        </button>
      </div>
    )
  }

  const news = narrow && !open && say && say !== readSay
  return (
    <div className="pet" data-mood={mood}>
      {open && (
        <section className="pet-chat" id="pet-chat" aria-labelledby="pet-chat-title">
          <header className="pet-head">
            <h2 id="pet-chat-title" className="pet-title">Pip</h2>
            {narrow && (
              <button type="button" className="pet-min" aria-label="Minimise Pip" onClick={() => toggle(true)}>
                <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M2 6h8" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>
              </button>
            )}
            <button type="button" className="pet-close" aria-label="Close chat" onClick={close}>
              <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M3 3l8 8M11 3l-8 8" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>
            </button>
          </header>
          <ol className="pet-log" role="log" aria-label="Pip's answers">
            {narrow && say && <li className="pet-say">{say}</li>}
            {log.length === 0 && <li className="pet-empty">Ask about a field, a document or what happens after you send.</li>}
            {log.map((m) => (
              <li key={m.id} className="pet-turn">
                <p className="pet-q">{m.q}</p>
                <p className="pet-answer">{m.a}</p>
                {m.contact && <ContactLine email={contact} className="pet-contact small" />}
                {m.sources.length > 0 && (
                  <ul className="pet-sources" aria-label="Sources">
                    {m.sources.map((s) => <li key={s.id} className="pet-source">{s.title}</li>)}
                  </ul>
                )}
              </li>
            ))}
            <li ref={bottom} aria-hidden="true" className="pet-end" />
          </ol>
          <form className="pet-form" onSubmit={submit}>
            <label htmlFor="pet-question" className="small muted">Ask Pip a question</label>
            <div className="pet-row">
              <input id="pet-question" ref={input} type="text" maxLength={500} autoComplete="off"
                     value={text} onChange={(e) => setText(e.target.value)} />
              <button type="submit" className="button primary" disabled={busy || !text.trim()}>Ask</button>
            </div>
          </form>
        </section>
      )}
      {narrow ? (
        // While the chat is open the hint is its first log item, which is announced already: one region only.
        !open && <p className="sr-only" aria-live="polite" aria-atomic="true">{say}</p>
      ) : (
        <div className="pet-speech">
          <p className="pet-bubble" aria-live="polite" aria-atomic="true">{say}</p>
          <button type="button" className="pet-min" aria-label="Minimise Pip" onClick={() => toggle(true)}>
            <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M2 6h8" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>
          </button>
        </div>
      )}
      <button ref={button} type="button" className={`pet-button glass${news ? ' has-news' : ''}`}
              aria-label={news ? 'Ask Pip, your helper (new hint)' : 'Ask Pip, your helper'}
              aria-expanded={open} aria-controls={open ? 'pet-chat' : undefined} onClick={() => setOpen((o) => !o)}>
        <PipFace mood={mood} />
      </button>
    </div>
  )
}
