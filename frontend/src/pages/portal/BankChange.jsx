// A vendor with an approved record asks us to pay into a new bank account. We show the newest request in plain
// words (never a reason, never a full account number) and, when nothing is waiting on us, the form for a new one.
// Two different people on our team approve every change; the vendor only ever sees five words.
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../../api.js'
import { BANK_FIELDS, BankFields, FileField } from '../../components/VendorFields.jsx'
import { dateOf } from '../../components/PortalStatus.jsx'
import useContact, { ContactLine } from '../../components/contact.jsx'
import { fileProblem } from './steps.js'
import useTitle from '../../useTitle.js'

const POLL_MS = 5000
const TONE = { Received: 'running', 'Being checked': 'running', 'We need something from you': 'vendor', Changed: 'approved', 'Not changed': 'rejected' }
const LINE = {
  Received: 'We have your request. We keep paying into your current account until the change is made.',
  'Being checked': 'We are checking your request. This includes a phone call to the number we already hold for you. Payments still go to your current account.',
  'We need something from you': 'Please send a new request with the corrections below. It replaces this one.',
  Changed: 'Done. We now pay you into the new account.',
  'Not changed': 'We did not change your bank details. Payments keep going to the account we already hold.',
}
const WAITING = ['Received', 'Being checked']
const OPTIONAL = ['bank_name']

const Chip = ({ word }) => <span className={`chip chip-${TONE[word] || 'running'}`}>{word}</span>

export default function BankChange() {
  useTitle('Change bank details')
  const [record, setRecord] = useState(null)       // {approved, country, legal_name}
  const [list, setList] = useState(null)
  const [current, setCurrent] = useState(null)     // the newest request, in full
  const [error, setError] = useState(null)
  const [form, setForm] = useState({})
  const [letter, setLetter] = useState(null)
  const [letterError, setLetterError] = useState(null)
  const [errors, setErrors] = useState({})
  const [sending, setSending] = useState(false)
  const [sendError, setSendError] = useState(null)
  const heading = useRef(null)
  const summary = useRef(null)
  const [focusTick, setFocusTick] = useState(0)
  const contact = useContact()

  const load = useCallback(async () => {
    const rows = await api.portalBankChanges()
    setList(rows)
    setCurrent(rows.length ? await api.portalBankChange(rows[0].id) : null)
  }, [])

  useEffect(() => {
    let alive = true
    api.portalBankRecord().then((r) => alive && setRecord(r)).catch((e) => alive && setError(e.message))
    load().catch((e) => alive && setError(e.message))
    return () => { alive = false }
  }, [load])

  const word = current?.status_word
  // While we are working on it, look again every 5 seconds (not while the tab is hidden).
  useEffect(() => {
    if (!WAITING.includes(word)) return undefined
    const timer = setInterval(() => document.visibilityState === 'visible' && load().catch(() => null), POLL_MS)
    return () => clearInterval(timer)
  }, [word, load])

  useEffect(() => { if (focusTick) heading.current?.focus() }, [focusTick])

  const required = (key) => !OPTIONAL.includes(key)
  const bankKeys = ['account_holder', 'bank_name', ...BANK_FIELDS.map(([k]) => k)]
  const bind = (key) => ({
    value: form[key] ?? '', error: errors[key], required: required(key),
    onChange: (e) => { setForm((f) => ({ ...f, [key]: e.target.value })); setErrors((x) => { const n = { ...x }; delete n[key]; return n }) },
  })

  async function send(e) {
    e.preventDefault()
    setSendError(null)
    const found = {}
    for (const key of bankKeys.filter(required)) if (!(form[key] || '').trim()) found[key] = 'Required'
    if (!letter) found.bank_letter = 'Attach the bank letter (PDF).'
    setErrors(found)
    if (Object.keys(found).length) {
      const first = [...bankKeys, 'bank_letter'].find((k) => found[k])
      summary.current?.focus()
      document.getElementById(`f-${first}`)?.focus()
      return
    }
    const bank = {}
    for (const key of bankKeys) {
      const value = (form[key] || '').trim()
      if (value) bank[key] = value
    }
    const body = new FormData()
    body.append('bank', JSON.stringify(bank))
    body.append('bank_letter', letter)
    setSending(true)
    try {
      await api.portalSendBankChange(body)
      setForm({})
      setLetter(null)
      await load()
      setFocusTick((n) => n + 1)
    } catch (err) {
      setSendError(err.message)
      setTimeout(() => summary.current?.focus(), 0)
    } finally {
      setSending(false)
    }
  }

  const chooseLetter = (e) => {
    const file = e.target.files?.[0]
    if (!file) return
    const problem = fileProblem(file)
    if (problem) { e.target.value = ''; setLetter(null); setLetterError(problem); return }
    setLetter(file)
    setLetterError(null)
    setErrors((x) => { const n = { ...x }; delete n.bank_letter; return n })
  }

  if (error && !record) {
    return (
      <div className="page narrow">
        <section className="panel notice" role="alert">
          <h1>We couldn't open this page</h1>
          <p className="lede">{error}</p>
          <Link className="button" to="/portal">Back to your submissions</Link>
        </section>
      </div>
    )
  }
  if (!record || !list) return <p className="empty" role="status">Loading…</p>
  if (!record.approved) {
    return (
      <div className="page narrow">
        <section className="panel notice">
          <h1>Change your bank details</h1>
          <p className="lede">You can ask for this once your company has been approved.</p>
          <Link className="button" to="/portal">Back to your submissions</Link>
        </section>
      </div>
    )
  }

  // A vendor record made before the app became India-only (ADR-0009): its bank can't be changed here.
  const outsideIndia = record.country && record.country !== 'IN'
  const canAsk = !outsideIndia && (!current || !WAITING.includes(word))
  const older = list.slice(1)
  const fieldProblem = Object.keys(errors).length > 0
  return (
    <div className="page narrow">
      <Link className="back" to="/portal">Your submissions</Link>
      <h1>Change your bank details</h1>
      <p className="lede">For {record.legal_name.replace(/\.$/, '')}. Until a change is finished, we keep paying into the account we already hold.</p>

      {current && (
        <section className="panel bank-request" aria-labelledby="bank-request-title">
          <h2 id="bank-request-title" ref={heading} tabIndex={-1}>Your request</h2>
          <p className="bank-request-meta">
            <Chip word={word} /> <span className="sub">Sent {dateOf(current.created_at)}</span>
          </p>
          <p>{LINE[word]}</p>
          {word === 'We need something from you' && (
            <ul className="plain">{(current.requests || []).map((r) => <li key={r}>{r}</li>)}</ul>
          )}
          {word === 'Not changed' && current.status_line && <p>{current.status_line}</p>}
          {word === 'Not changed' && <ContactLine email={contact} />}
        </section>
      )}

      {outsideIndia && (
        <section className="panel notice">
          <p className="lede">Your company is registered outside India, so its bank details can't be changed here.
            Please write to the procurement team.</p>
          <ContactLine email={contact} />
        </section>
      )}

      {canAsk && (
        <form className="panel bank-form" onSubmit={send} noValidate aria-labelledby="bank-form-title">
          <h2 id="bank-form-title">{current ? 'Ask for a different change' : 'Your new bank account'}</h2>
          <p className="lede">Enter the account you want us to pay into, and attach a letter from that bank (PDF, up to 10 MB) that shows the account holder name and number.</p>
          {(sendError || fieldProblem) && (
            <p className="error" role="alert" tabIndex={-1} ref={summary}>
              {sendError || 'Please fill in the fields marked below.'}
            </p>
          )}
          <div className="bank-fields">
            <BankFields bind={bind} lookupIfsc={api.portalIfsc} />
            <FileField name="bank_letter" label="Bank letter (PDF)" note="From your new bank, on the account above."
                       error={letterError || errors.bank_letter} chosen={letter?.name} onChange={chooseLetter}
                       onRemove={() => { setLetter(null); const el = document.getElementById('f-bank_letter'); if (el) el.value = '' }} />
          </div>
          <p className="sub">Account details are checked like the ones you gave us first.</p>
          <button className="button primary" type="submit" disabled={sending}>{sending ? 'Sending…' : 'Send the request'}</button>
        </form>
      )}

      {older.length > 0 && (
        <section className="panel bank-older-panel" aria-labelledby="bank-older-title">
          <h2 id="bank-older-title">Earlier requests</h2>
          <ul className="plain bank-older">
            {older.map((r) => <li key={r.id}><span className="sub">{dateOf(r.created_at)}</span> <Chip word={r.status_word} /></li>)}
          </ul>
        </section>
      )}
    </div>
  )
}
