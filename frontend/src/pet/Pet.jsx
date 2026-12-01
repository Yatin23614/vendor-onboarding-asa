// Pip, the helper pet. Three parts: the pet itself (a glass control button), a solid speech bubble, and a
// solid chat panel. Pip only guides: it never approves or rejects anything.
import { useEffect, useRef, useState } from 'react'
import PipFace from './PipFace.jsx'
import usePet from './usePet.js'
import useContact, { ContactLine } from '../components/contact.jsx'

export default function Pet({ step, intro, payload }) {
  const { mood, say, busy, log, minimised, setMinimised, ask } = usePet({ step, intro, payload })
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  const button = useRef(null)
  const input = useRef(null)
  const bottom = useRef(null)
  const toggled = useRef(false)
  const contact = useContact()

  useEffect(() => { if (open) input.current?.focus() }, [open])
  // Minimise and restore swap the button for a new one: keep the keyboard focus on it (not on page load).
  useEffect(() => {
    if (toggled.current) button.current?.focus()
    toggled.current = false
  }, [minimised])
  const toggle = (on) => { toggled.current = true; setOpen(false); setMinimised(on) }
  useEffect(() => { bottom.current?.scrollIntoView?.({ block: 'nearest' }) }, [log.length])

  function onKeyDown(e) {
    if (e.key === 'Escape' && open) {
      e.stopPropagation()
      setOpen(false)
      button.current?.focus()
    }
  }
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
          <PipFace mood="idle" size={34} />
        </button>
      </div>
    )
  }

  return (
    <div className="pet" data-mood={mood} onKeyDown={onKeyDown}>
      {open && (
        <section className="pet-chat" id="pet-chat" aria-label="Chat with Pip">
          <ol className="pet-log" role="log" aria-label="Pip's answers">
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
      <div className="pet-speech">
        <p className="pet-bubble" aria-live="polite" aria-atomic="true">{say}</p>
        <button type="button" className="pet-min" aria-label="Minimise Pip" onClick={() => toggle(true)}>
          <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M2 6h8" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>
        </button>
      </div>
      <button ref={button} type="button" className="pet-button glass" aria-label="Ask Pip, your helper"
              aria-expanded={open} aria-controls={open ? 'pet-chat' : undefined} onClick={() => setOpen((o) => !o)}>
        <PipFace mood={mood} />
      </button>
    </div>
  )
}
