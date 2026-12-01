// The step-by-step company form. One `form` object, the attached `files` and the current `step` id live here
// in React state only: nothing is written to browser storage (bank details can be typed on a shared computer).
// The pet (Task 10) reads `{step, form}` through `hintPayload` in steps.js.
import { useEffect, useRef, useState } from 'react'
import { useBlocker, useNavigate } from 'react-router-dom'
import { api, DOC_LABELS } from '../../api.js'
import { useAuth } from '../../auth.jsx'
import { BankFields, buildBody, CompanyFields, ContactFields, FileField, TaxFields } from '../../components/VendorFields.jsx'
import Pet from '../../pet/Pet.jsx'
import { EMPTY_FORM, hasValues, hintPayload, insuranceReason, missing, requiredDocuments, STEP_IDS, STEPS, summary, toSubmission } from './steps.js'
import useFiles from './useFiles.js'

export default function PortalNew() {
  const { user } = useAuth()
  const prefill = user?.company_name || ''
  const [form, setForm] = useState(() => ({ ...EMPTY_FORM, legal_name: prefill }))
  const [step, setStep] = useState('company')
  const [errors, setErrors] = useState({})
  const [focusTick, setFocusTick] = useState(0)
  const [sending, setSending] = useState(false)
  const [sendError, setSendError] = useState(null)
  const { files, fileErrors, choose, remove, clearError } = useFiles()
  const navigate = useNavigate()
  const heading = useRef(null)
  const sent = useRef(false)
  const first = useRef(true)

  const index = STEP_IDS.indexOf(step)
  const dirty = !sent.current && hasValues({ ...form, legal_name: form.legal_name === prefill ? '' : form.legal_name }, files)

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

  const country = form.country
  const set = (key, value) => {
    setForm((f) => ({ ...f, [key]: value }))
    setErrors((e) => { if (!e[key]) return e; const next = { ...e }; delete next[key]; return next })
  }
  const bind = (key) => ({ value: form[key] ?? '', onChange: (e) => set(key, e.target.value), error: errors[key] })
  const go = (id) => { setErrors({}); setSendError(null); setStep(id) }

  function next() {
    const problems = { ...missing(step, form, files), ...fileErrors }
    if (Object.keys(problems).length) {
      setErrors(problems)
      setFocusTick((t) => t + 1)
      return
    }
    go(STEP_IDS[index + 1])
  }

  async function send() {
    setSending(true)
    setSendError(null)
    try {
      const { run_id } = await api.portalSubmit(buildBody(toSubmission(form), (d) => files[d]))
      sent.current = true
      navigate(`/portal/runs/${run_id}`)
    } catch (e) {
      setSendError(e.message)
      setSending(false)
    }
  }

  const required = requiredDocuments(form)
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

      <section className="step-card" aria-labelledby="step-title">
        <h2 id="step-title" ref={heading} tabIndex={-1}>{STEPS[index].label}</h2>
        {step !== 'review' && (
          <form className="step-fields" noValidate onSubmit={(e) => { e.preventDefault(); next() }}>
            {step === 'company' && <CompanyFields country={country} setCountry={(c) => set('country', c)}
              bind={(k) => ({ ...bind(k), required: ['legal_name', 'line1', 'city', 'postal_code'].includes(k) })} />}
            {step === 'tax' && <TaxFields country={country} bind={(k) => ({ ...bind(k), required: true })} />}
            {step === 'bank' && <BankFields country={country}
              bind={(k) => ({ ...bind(k), required: !['bank_name', 'swift'].includes(k) && !(country === 'GB' && k === 'iban') })} />}
            {step === 'contact' && <ContactFields bind={(k) => ({ ...bind(k), required: k !== 'spend' })} />}
            {step === 'documents' && (
              <>
                <p className="lede wide-row">PDF files only, up to 10 MB each. Documents marked needed must be attached to go on.</p>
                {[...required, ...Object.keys(DOC_LABELS).filter((d) => !required.includes(d))].map((doc) => (
                  <FileField key={doc} name={doc} label={DOC_LABELS[doc]}
                             note={required.includes(doc) ? (doc === 'insurance_certificate' ? `Needed. ${why}` : 'Needed.') : 'Optional.'}
                             error={fileErrors[doc] || errors[doc]} chosen={files[doc]?.name}
                             onChange={(e) => { choose(doc, e); setErrors((x) => { const n = { ...x }; delete n[doc]; return n }) }}
                             onRemove={() => { remove(doc); clearError(doc) }} />
                ))}
              </>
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

      <Pet step={step} intro={STEPS[index].intro} payload={step === 'review' ? null : hintPayload(step, form, files)} />

      {blocker.state === 'blocked' && (
        <div className="scrim">
          <div className="dialog" role="alertdialog" aria-modal="true" aria-labelledby="leave-title"
               onKeyDown={(e) => e.key === 'Escape' && blocker.reset()}>
            <h2 id="leave-title">Leave without sending?</h2>
            <p>What you have typed will be lost.</p>
            <div className="step-actions">
              <button className="button primary" autoFocus onClick={() => blocker.reset()}>Stay</button>
              <button className="button" onClick={() => blocker.proceed()}>Leave</button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
