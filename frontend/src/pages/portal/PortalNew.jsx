// The step-by-step company form. One `form` object, the attached `files` and the current `step` id live here
// in React state only: nothing is written to browser storage (bank details can be typed on a shared computer).
// The pet (Task 10) reads `{step, form}` through `hintPayload` in steps.js.
import { useCallback, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useBlocker, useNavigate } from 'react-router-dom'
import { api } from '../../api.js'
import { useAuth } from '../../auth.jsx'
import { BankFields, buildBody, CompanyFields, ContactFields, CountrySelect, FileField, isRequired, labelOf, legalNameHint, TaxFields } from '../../components/VendorFields.jsx'
import { bankFields, companyFields, countryInText, docHint, docLabel, taxFields } from '../../countries.js'
import DocCheck, { checkId } from '../../components/DocCheck.jsx'
import { attentionList } from './docCheck.js'
import { formatProblem, formatProblems } from '../../formats.js'
import Pet from '../../pet/Pet.jsx'
import { changeCountry, clock, documentSlots, EMPTY_FORM, fromSubmission, hasValues, hintPayload, insuranceReason, introFor, missing, requiredDocuments, savedAt, STEP_IDS, STEPS, summary, toSubmission } from './steps.js'
import useFiles from './useFiles.js'
import useTitle from '../../useTitle.js'

const AUTOSAVE_MS = 2000
// The fields of each step whose format the server checks (formats.js mirrors those rules), for the country.
const COMMON_FORMAT_KEYS = { company: ['lei'], contact: ['email', 'phone'] }
const OWN_FIELDS = { company: companyFields, tax: taxFields, bank: bankFields }
const formatKeys = (step, country) =>
  [...(COMMON_FORMAT_KEYS[step] || []), ...(OWN_FIELDS[step]?.(country) || []).map((f) => f.key)]

export default function PortalNew() {
  const { user } = useAuth()
  const prefill = user?.company_name || ''
  const [form, setForm] = useState(() => ({ ...EMPTY_FORM, legal_name: prefill }))
  const [step, setStep] = useState('company')
  const [errors, setErrors] = useState({})
  const [focusTick, setFocusTick] = useState(0)
  const [nextAttempted, setNextAttempted] = useState(false)
  // Format hints are a warning: shown once on Next; pressing Next again with the same values goes on (the server decides).
  const [formatNote, setFormatNote] = useState(false)
  const warned = useRef('')
  const [sending, setSending] = useState(false)
  const [sendError, setSendError] = useState(null)
  const { files, fileErrors, choose, remove, clearError, clearAll, checks, reviews, askReview, undoReview, setNote, documentReviews, announcement } = useFiles({ live: true, country: form.country })
  // The short notice after a country change cleared fields or files.
  const [countryNote, setCountryNote] = useState('')
  const navigate = useNavigate()
  const heading = useRef(null)
  const sent = useRef(false)
  const first = useRef(true)

  // The draft kept on the server (values only, never files). `draftState`: loading | banner (a draft waits for
  // the vendor's choice) | ready (saving on). `savedKey` is the form as last saved; a form that differs from it is unsaved.
  const [draftState, setDraftState] = useState('loading')
  const [offered, setOffered] = useState(null)
  const [savedKey, setSavedKey] = useState(() => JSON.stringify({ ...EMPTY_FORM, legal_name: prefill }))
  const [status, setStatus] = useState({ text: '', problem: false })
  const base = useRef(null)      // the draft time (or, with no draft, the server time) the server last gave us
  const formRef = useRef(form)
  const chain = useRef(Promise.resolve())
  const stopped = useRef(false)  // the form was sent from another window: saving stops
  formRef.current = form

  const index = STEP_IDS.indexOf(step)
  const hasNextProblems = nextAttempted && (Object.keys(fileErrors).length > 0 ||
    Object.keys(missing(step, form, files)).length > 0 ||
    Object.keys(formatProblems(formatKeys(step, form.country), form)).length > 0)
  const validationProblem = hasNextProblems
    ? 'Please complete the required fields and check the highlighted details before continuing.' : null
  // Once the attempted step is corrected, further typing is a fresh attempt.
  useEffect(() => { if (nextAttempted && !hasNextProblems) setNextAttempted(false) }, [nextAttempted, hasNextProblems])
  useTitle(`Step ${index + 1} of ${STEPS.length}: ${STEPS[index].label} - Add your company`)
  const formKey = JSON.stringify(form)
  const typed = hasValues({ ...form, legal_name: form.legal_name === prefill ? '' : form.legal_name }, {})
  const unsavedValues = typed && formKey !== savedKey
  const dirty = !sent.current && (unsavedValues || Object.keys(files).length > 0)

  useEffect(() => {
    let live = true
    // Always a 200: with no draft, `data` is null and `server_time` is the time to send with the first save.
    api.portalDraft().then((draft) => {
      if (!live) return
      if (draft?.data) {
        setOffered(draft)
        setDraftState('banner')
      } else {
        base.current = draft?.server_time || null
        setDraftState('ready')
      }
    }).catch(() => {
      if (!live) return
      setDraftState('ready')  // the draft could not be read: the form still works, and the first save names no time
    })
    return () => { live = false }
  }, [])

  // One save at a time, in order. Each takes the newest form when its turn comes.
  const save = useCallback(() => {
    const run = async () => {
      const current = formRef.current
      const key = JSON.stringify(current)
      if (stopped.current) return false
      try {
        const { updated_at } = await api.portalSaveDraft(toSubmission(current), base.current)
        base.current = updated_at
        setSavedKey(key)
        setStatus({ text: savedAt(updated_at), problem: false })
        return true
      } catch (e) {
        if (e.status === 409) {
          stopped.current = true
          setStatus({ text: 'This form was already sent from another window.', problem: true })
        } else {
          setStatus({ text: e.message || "We couldn't save. We'll try again.", problem: true })
        }
        return false
      }
    }
    const result = chain.current.then(run)
    chain.current = result.catch(() => {})
    return result
  }, [])

  // Two seconds after the last change.
  useEffect(() => {
    if (draftState !== 'ready' || !unsavedValues || sent.current || stopped.current) return undefined
    const timer = setTimeout(save, AUTOSAVE_MS)
    return () => clearTimeout(timer)
  }, [draftState, unsavedValues, formKey, save])

  const resume = () => {
    const restored = fromSubmission(offered.data)
    base.current = offered.updated_at
    setForm({ ...restored, legal_name: restored.legal_name || prefill })
    setSavedKey(JSON.stringify({ ...restored, legal_name: restored.legal_name || prefill }))
    setStatus({ text: savedAt(offered.updated_at), problem: false })
    setDraftState('ready')
  }
  // Ready at once, so nothing typed straight after the click is lost (the form is inert while the banner shows).
  // The delete goes on the save chain, so an autosave can't reach the server first and then be deleted.
  const startAgain = () => {
    base.current = offered.updated_at
    setStatus({ text: '', problem: false })
    setDraftState('ready')
    const removal = chain.current.then(() => api.portalDeleteDraft()).catch(() => { /* the next save replaces it anyway */ })
    chain.current = removal
    requestAnimationFrame(() => heading.current?.focus())  // the banner, and its focused button, are gone
  }
  async function finishLater() {
    if (typed && formKey !== savedKey && !(await save())) return  // a failed save keeps the vendor here
    sent.current = true  // saved: the leave guard has nothing to ask about
    navigate('/portal')
  }

  // Unsent values: the browser asks before the tab closes or reloads, and the app asks before a route change.
  useEffect(() => {
    if (!dirty) return undefined
    const warn = (e) => { e.preventDefault(); e.returnValue = '' }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])
  const blocker = useBlocker(({ currentLocation, nextLocation }) =>
    dirty && !sent.current && currentLocation.pathname !== nextLocation.pathname)

  // The step heading takes focus on each step change (not on the first load).
  useEffect(() => {
    if (first.current) { first.current = false; return }
    heading.current?.focus()
  }, [step])
  // After a failed Next, focus the first field that shows an error.
  useEffect(() => {
    if (focusTick) document.querySelector('[aria-invalid="true"]')?.focus()
  }, [focusTick])

  const set = (key, value) => {
    setForm((f) => ({ ...f, [key]: value }))
    setErrors((e) => { if (!e[key]) return e; const next = { ...e }; delete next[key]; return next })
  }
  // On leaving a field, its format hint (or none). A "Required" error stays until the vendor types.
  const checkFormat = (key) => {
    const problem = formatProblem(key, formRef.current[key], formRef.current.country)
    setErrors((e) => {
      if (problem) return e[key] === problem ? e : { ...e, [key]: problem }
      if (!e[key] || e[key] === 'Required') return e
      const nextErrors = { ...e }
      delete nextErrors[key]
      return nextErrors
    })
  }
  // Not when the focus goes to Back or Next: the hint would push the button down under the pointer and the click
  // would miss it. Next checks every field anyway.
  const bind = (key) => ({ value: form[key] ?? '', onChange: (e) => set(key, e.target.value), error: errors[key],
    onBlur: (e) => { if (!e.relatedTarget?.closest?.('.step-actions')) checkFormat(key) } })
  const go = (id) => { setNextAttempted(false); setErrors({}); setSendError(null); setFormatNote(false); setCountryNote(''); setStep(id) }

  // A new country: its own tax, bank and company-number fields, and its own documents. What was typed for the old
  // country is cleared (it could not be sent: the server refuses another country's fields), and the vendor is told.
  const pickCountry = (code) => {
    const before = formRef.current
    const { form: next, cleared } = changeCountry(before, code)
    const hadFiles = Object.keys(files).length > 0
    if (next === before) return
    setForm(next)
    setErrors((e) => { const n = { ...e }; delete n.country; for (const k of cleared) delete n[k]; return n })
    if (hadFiles) clearAll()
    if (before.country && (cleared.length || hadFiles)) {
      // "Account number" reads "account number" mid-sentence; "EIN", "IBAN" and "GST ..." keep their capitals.
      const words = (k) => labelOf(k, before.country).replace(' (optional)', '').replace(/^([A-Z][a-z])/, (m) => m.toLowerCase())
      const what = [...cleared.map(words), ...(hadFiles ? ['the attached documents'] : [])].join(', ')
      setCountryNote(`You changed the country to ${countryInText(code) || 'none'}, so we cleared: ${what}. ` +
        'These are different in each country, so please fill them in again.')
    } else {
      setCountryNote('')
    }
  }

  function next() {
    // A file just refused is the problem to fix first: don't bury it under every empty box turning "Required".
    const problems = Object.keys(fileErrors).length ? { ...fileErrors } : missing(step, form, files)
    if (Object.keys(problems).length) {
      setNextAttempted(true)
      setErrors(problems)
      setFocusTick((t) => t + 1)
      return
    }
    const keys = formatKeys(step, form.country)
    const formats = formatProblems(keys, form)
    const key = `${step}:${JSON.stringify(formats)}:${keys.map((k) => form[k]).join('|')}`
    if (Object.keys(formats).length && warned.current !== key) {
      setNextAttempted(true)
      warned.current = key
      setErrors(formats)
      setFormatNote(true)
      setFocusTick((t) => t + 1)
      return
    }
    go(STEP_IDS[index + 1])
  }

  async function send() {
    setSending(true)
    setSendError(null)
    stopped.current = true  // no autosave races the send; a late one is refused by the server anyway
    try {
      await chain.current  // a save already on its way lands first, so it is not answered 409 after the send
      // The vendor's "send it for review" choices go with the form; the live check results don't (the server reads
      // every file again and never trusts what the page says about it).
      const { run_id } = await api.portalSubmit(buildBody({ ...toSubmission(form), document_reviews: documentReviews() }, (d) => files[d]))
      sent.current = true
      navigate(`/portal/track/${run_id}`)
    } catch (e) {
      setSendError(e.message)
      setSending(false)
      stopped.current = false
    }
  }

  const required = requiredDocuments(form)
  const country = form.country
  const attention = attentionList(files, checks, reviews, form.country)
  const why = insuranceReason(form)

  return (
    <div className="page narrow has-pet">
      <h1>Add your company</h1>
      <div className="step-pill glass" role="group" aria-label="Progress">
        <p className="step-text" aria-current="step">Step {index + 1} of {STEPS.length}: {STEPS[index].label}</p>
        <div className="step-dots" aria-hidden="true">
          {STEPS.map((s, i) => <span key={s.id} className={i <= index ? 'on' : ''} />)}
        </div>
      </div>

      {draftState === 'banner' && (
        <div className="banner draft-banner" role="group" aria-label="Saved draft">
          <p>You have a saved draft from {clock(offered.updated_at)}.</p>
          <div className="step-actions">
            <button type="button" className="button primary" onClick={resume}>Continue where you left off</button>
            <button type="button" className="button" onClick={startAgain}>Start again</button>
          </div>
        </div>
      )}
      <div className="draft-bar">
        <p className={`draft-status${status.problem ? ' problem' : ''}`} role="status" aria-live="polite">{status.text}</p>
        <button type="button" className="link" disabled={draftState !== 'ready' || sending} onClick={finishLater}>Save and finish later</button>
      </div>

      <section className="step-card" aria-labelledby="step-title" inert={draftState === 'banner' ? true : undefined}>
        <h2 id="step-title" ref={heading} tabIndex={-1}>{STEPS[index].label}</h2>
        {step !== 'review' && (
          <form className="step-fields" noValidate onSubmit={(e) => { e.preventDefault(); next() }}>
            {step !== 'documents' && <p className="req-legend wide-row"><span aria-hidden="true">*</span> Required</p>}
            {countryNote && <p className="banner country-note wide-row" role="status">{countryNote}</p>}
            {step === 'company' && (
              <>
                <CountrySelect country={country} onCountry={pickCountry} error={errors.country} />
                <CompanyFields country={country}
                  bind={(k) => ({ ...bind(k), required: isRequired(k, country),
                    ...(k === 'legal_name' && prefill && form.legal_name === prefill
                      ? { hint: `Filled in from your account. Change it if your legal name is different. ${legalNameHint(country)}` } : {}) })} />
              </>
            )}
            {step === 'tax' && <TaxFields country={country} bind={(k) => ({ ...bind(k), required: isRequired(k, country) })} />}
            {step === 'bank' && <BankFields country={country} bind={(k) => ({ ...bind(k), required: isRequired(k, country) })} lookupIfsc={api.portalIfsc} />}
            {step === 'contact' && <ContactFields bind={(k) => ({ ...bind(k), required: isRequired(k) })} />}
            {step === 'documents' && (
              <>
                <p className="lede wide-row">The documents for a company registered in {countryInText(country)}. PDF files only, up to 10 MB each. Documents marked * must be attached to go on.</p>
                <p className="lede wide-row">Files aren't saved in drafts. Attach them again before you send.</p>
                <p className="lede wide-row">We take a quick look at each file as you attach it. It's only advice: you can always go on.</p>
                {documentSlots(form).map((doc) => (
                  <FileField key={`${country}-${doc}`} name={doc} label={docLabel(country, doc)} required={required.includes(doc)}
                             note={required.includes(doc) && doc === 'insurance_certificate' ? `Needed. ${why}`
                               : `${required.includes(doc) ? 'Needed.' : 'Optional.'} ${docHint(country, doc)}`.trim()}
                             error={fileErrors[doc] || errors[doc]} chosen={files[doc]?.name}
                             describedBy={files[doc] && checks[doc] ? checkId(doc) : undefined}
                             onChange={(e) => { choose(doc, e); setErrors((x) => { const n = { ...x }; delete n[doc]; return n }) }}
                             onRemove={() => { remove(doc); clearError(doc) }}>
                    {files[doc] && <DocCheck doc={doc} check={checks[doc]} review={reviews[doc]} onAskReview={() => askReview(doc)}
                                             onUndo={() => undoReview(doc)} onNote={(note) => setNote(doc, note)} />}
                  </FileField>
                ))}
              </>
            )}
            {formatNote && Object.keys(errors).length > 0 && (
              <p className="field-hint wide-row" role="status">
                Please check the highlighted fields. If you are sure they are right, press Next again.
              </p>
            )}
            <div className="step-actions wide-row">
              {index > 0 && <button type="button" className="button" onClick={() => go(STEP_IDS[index - 1])}>Back</button>}
              <button type="submit" className="button primary">Next</button>
            </div>
          </form>
        )}
        {step === 'review' && (
          <div className="review">
            <p className="lede">Check what you are sending. You can still change anything.</p>
            {summary(form, files).map((g) => (
              <section key={g.step} className="review-group" aria-labelledby={`g-${g.step}`}>
                <div className="review-head">
                  <h3 id={`g-${g.step}`}>{g.title}</h3>
                  <button type="button" className="link" aria-label={`Edit ${g.title.toLowerCase()} details`} onClick={() => go(g.step)}>Edit</button>
                </div>
                <dl>
                  {g.rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}
                </dl>
              </section>
            ))}
            {attention.length > 0 && (
              <section className="review-group attention" aria-labelledby="g-attention">
                <div className="review-head">
                  <h3 id="g-attention">Documents to look at</h3>
                  <button type="button" className="link" aria-label="Edit documents" onClick={() => go('documents')}>Edit</button>
                </div>
                <ul className="attention-list">
                  {attention.map((a) => (
                    <li key={a.doc}>
                      <strong>{a.label}</strong>
                      {a.reasons.map((r) => <span key={r} className="sub">{r}</span>)}
                      <span className={`attention-choice${a.pending ? ' pending' : ''}`}>{a.choice}</span>
                    </li>
                  ))}
                </ul>
              </section>
            )}
            {sendError && <p className="error" role="alert">{sendError}</p>}
            <div className="step-actions">
              <button type="button" className="button" onClick={() => go('documents')}>Back</button>
              <button type="button" className="button primary" disabled={sending} onClick={send}>
                {sending ? 'Sending…' : 'Send for checking'}
              </button>
            </div>
          </div>
        )}
      </section>

      {/* Outside the step body, so a check result that arrives after Next is still announced. */}
      <p className="sr-only" aria-live="polite" aria-atomic="true">{announcement}</p>
      <Pet step={step} intro={introFor(step, form.country)} payload={step === 'review' ? null : hintPayload(step, form, files)} validationProblem={validationProblem} />

      {blocker.state === 'blocked' && <LeaveDialog onStay={() => blocker.reset()} onLeave={() => blocker.proceed()} />}
    </div>
  )
}

// "Leave without sending?" as a real modal: outside the app root (which turns inert, so Tab stays in the dialog
// and the page behind can't be clicked or read), and Escape anywhere means Stay.
function LeaveDialog({ onStay, onLeave }) {
  const stay = useRef(null)
  const box = useRef(null)
  const stayRef = useRef(onStay)
  stayRef.current = onStay
  useEffect(() => {
    const root = document.getElementById('root')
    const before = document.activeElement
    root?.setAttribute('inert', '')
    stay.current?.focus()
    const esc = (e) => {
      if (e.key === 'Escape') { e.preventDefault(); stayRef.current(); return }
      if (e.key !== 'Tab') return
      // Keep Tab inside the dialog (the page behind is inert, but the browser's own bar is not).
      const buttons = [...(box.current?.querySelectorAll('button') || [])]
      if (!buttons.length) return
      const at = buttons.indexOf(document.activeElement)
      const to = e.shiftKey ? (at <= 0 ? buttons.length - 1 : at - 1) : (at === -1 || at === buttons.length - 1 ? 0 : at + 1)
      e.preventDefault()
      buttons[to].focus()
    }
    document.addEventListener('keydown', esc)
    return () => {
      document.removeEventListener('keydown', esc)
      root?.removeAttribute('inert')
      if (before && document.contains(before)) before.focus()
    }
  }, [])
  return createPortal(
    <div className="scrim">
      <div className="dialog" ref={box} role="alertdialog" aria-modal="true" aria-labelledby="leave-title" aria-describedby="leave-text">
        <h2 id="leave-title">Leave without sending?</h2>
        <p id="leave-text">What you have typed will be lost.</p>
        <div className="step-actions">
          <button className="button primary" ref={stay} onClick={onStay}>Stay</button>
          <button className="button" onClick={onLeave}>Leave</button>
        </div>
      </div>
    </div>,
    document.body,
  )
}
