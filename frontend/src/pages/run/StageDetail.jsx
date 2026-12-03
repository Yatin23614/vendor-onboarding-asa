// The right-hand panel of the run view: what one stage found. Documents read (and by what), the scan
// checks, the risk score and the stage's checks.
import { DOC_LABELS } from '../../api.js'
import { taxLabel } from '../../countries.js'
import { can, useAuth } from '../../auth.jsx'
import { Email, Fact, PERCENT } from './shared.jsx'

const METHOD = {
  local_text: 'Read locally from the text layer',
  llm_text: 'Read by the LLM',
  llm_vision: 'Read from the scan by the LLM',
  rules_fallback: 'Read by the label reader (LLM unavailable)',
  ocr_tesseract: 'Read from the scan by Tesseract OCR',
  ocr_rapidocr: 'Read from the scan by RapidOCR',
  none: 'Could not be read',
}

export default function StageDetail({ stage, run }) {
  if (stage.state === 'waiting') return <p className="muted">Not started yet.</p>
  if (stage.state === 'running') return <p className="muted">{stage.label}…</p>
  const data = stage.data || {}

  if (stage.id === 'intake') {
    const sub = run.submission
    return (
      <>
        <h2>{stage.label}</h2>
        <dl className="facts">
          <Fact k="Legal name" v={sub.company?.legal_name} />
          <Fact k="Business type" v={sub.company?.entity_type?.replaceAll('_', ' ')} />
          {/* The tax ID by the name its country uses (GSTIN, EIN, UK VAT number, ...); a run with no country is India's. */}
          <Fact k={taxLabel(run.country || 'IN')} v={sub.tax?.tax_id} />
          {sub.tax?.pan && <Fact k="PAN" v={sub.tax.pan} />}
          <Fact k="Account holder" v={sub.bank?.account_holder} />
          {/* IFSC (India), routing number (US), sort code (UK) or IBAN (Germany, or a UK vendor who gave one). */}
          <Fact k="Bank account" v={sub.bank?.iban || [sub.bank?.ifsc || sub.bank?.routing_number || sub.bank?.sort_code, sub.bank?.account_number].filter(Boolean).join(' / ')} />
          <Fact k="Contact" v={[sub.contact?.name, sub.contact?.email].filter(Boolean).join(', ')} />
          <Fact k="Supplies" v={sub.category?.replaceAll('_', ' ')} />
          <Fact k="Spend per year" v={sub.annual_spend_usd ? `$${sub.annual_spend_usd.toLocaleString()}` : null} />
        </dl>
        <h3>Documents received</h3>
        {data.documents?.length ? (
          <ul className="plain">{data.documents.map((d) => <li key={d.type}>{d.label}: {d.filename}</li>)}</ul>
        ) : <p className="muted">None.</p>}
      </>
    )
  }

  if (stage.id === 'decision') {
    return (
      <>
        <h2>{stage.label}</h2>
        <p>{stage.summary}</p>
        <h3>How the decision is made</h3>
        <ol className="rules">
          <li>Any hard stop (fraud signal, inactive tax registration, sanctions, duplicate) means <b>rejected</b>.</li>
          <li>Otherwise, anything the vendor can fix means <b>waiting on vendor</b>, with a list of what to send.</li>
          <li>Otherwise, anything a person must judge means <b>waiting on review</b>.</li>
          <li>Otherwise <b>approved</b>, and the vendor is added to the vendor master.</li>
        </ol>
        <p className="muted small">
          The LLM only reads documents. These rules make the decision, so the same submission always gets the same answer.
        </p>
      </>
    )
  }

  if (stage.id === 'notify') {
    return (
      <>
        <h2>{stage.label}</h2>
        <p>{stage.summary}</p>
        {data.subject && <Email message={data} />}
      </>
    )
  }

  return (
    <>
      <h2>{stage.label}</h2>
      <p className="muted">{stage.summary}</p>
      {data.extractions && <Extractions items={data.extractions} />}
      {stage.id === 'risk' && <RiskPanel risk={data.risk} />}
      <CheckList checks={data.checks || []} />
    </>
  )
}

function ReaderNote({ d }) {
  if (d.reader === 'local' && d.confirmed_by?.length) {
    return (
      <p className="reader reader-local">
        <b>No LLM needed.</b> Backed up by: {d.confirmed_by.join(', ')}.
      </p>
    )
  }
  if (d.escalated_because?.length) {
    return (
      <p className="reader reader-llm">
        <b>{d.reader === 'llm' ? 'Asked the LLM' : 'Could not confirm locally'}</b> because {d.escalated_because.join('; ')}.
      </p>
    )
  }
  return null
}

function Extractions({ items }) {
  const { user } = useAuth()
  const seesBankLetter = can(user, 'reviewer')  // the server refuses a viewer the bank letter (full account number)
  if (!items.length) return <p className="muted">No documents to read.</p>
  return (
    <div className="docs">
      {items.map((d) => (
        <article key={d.type} className="doc">
          <header>
            <h3>{d.label}</h3>
            {d.type !== 'bank_letter' || seesBankLetter
              ? <a href={`/api/documents/${d.document_id}`} target="_blank" rel="noreferrer">{d.filename}</a>
              : <span className="muted">{d.filename} (reviewers only)</span>}
          </header>
          <p className={`method m-${d.method}`}>
            {METHOD[d.method] || d.method}
            {d.detected_type !== d.type && d.readable && (
              <b> It is actually {DOC_LABELS[d.detected_type]?.toLowerCase() || `a${d.detected_type === 'invoice' ? 'n' : ''} ${d.detected_type}`}.</b>
            )}
          </p>
          {Object.keys(d.fields).length > 0 && (
            <dl className="facts compact">
              {Object.entries(d.fields).map(([k, v]) => <Fact key={k} k={k.replaceAll('_', ' ')} v={v} />)}
            </dl>
          )}
          {d.discarded_fields && (
            <div className="discarded">
              <p className="small"><b>Set aside, not used:</b> what the reader claimed to see in this unreadable image</p>
              <dl className="facts compact">
                {Object.entries(d.discarded_fields).map(([k, v]) => <Fact key={k} k={k.replaceAll('_', ' ')} v={v} />)}
              </dl>
            </div>
          )}
          <ReaderNote d={d} />
          {d.notes && !d.confirmed_by?.length && !d.escalated_because?.length && <p className="muted small">{d.notes}</p>}
          {d.scan && <ScanFacts scan={d.scan} />}
          {d.authenticity && <FileTraces a={d.authenticity} />}
        </article>
      ))}
    </div>
  )
}

function ScanFacts({ scan }) {
  const { user } = useAuth()
  // The editing map shows part of the scan (on a bank letter, the account number): the server gives it to
  // reviewers and admins only, like the bank letter itself.
  const seesMap = can(user, 'reviewer')
  const chance = scan.unreadable_chance
  return (
    <div className="scan-facts">
      <p className="scan-title">Scanned page, checked as an image</p>
      {chance != null && (
        <Meter label="Chance it is unreadable" value={chance} bad={chance >= 0.8}
               note={scan.problems?.length ? scan.problems.join(', ') : 'looks clear'} />
      )}
      {scan.ela_score != null && scan.forgery_status !== 'off' && (
        <p className="small">
          Signs of editing:{' '}
          <b className={scan.edited ? 'bad' : 'good'}>{scan.edited ? 'a pasted-in area stands out' : 'none found'}</b>
          <span className="muted"> (score {scan.ela_score.toFixed(2)}{scan.forgery_status === 'shadow' && ', model in shadow'})</span>
        </p>
      )}
      {scan.ela_map && !seesMap && <p className="muted small">The editing map is for reviewers only.</p>}
      {scan.ela_map && seesMap && (
        <figure className="ela">
          <img src={`/api/ela/${scan.ela_map}`} alt="The scan with the areas that look pasted in outlined in red" />
          <figcaption className="muted small">Outlined in red: parts of the image that were compressed differently from the rest of the page.</figcaption>
        </figure>
      )}
    </div>
  )
}

const SIGNATURE = {
  intact: ['good', 'signed, and unchanged since signing'],
  changed: ['bad', 'signed, but changed after signing'],
  invalid: ['bad', 'signature does not match the file'],
  untrusted: ['bad', 'signed by an issuer we do not trust'],
  not_checked: ['muted', 'signed, not checked here'],
}

// What the file itself says (ADR-0012): signature, editing software, reuse by another vendor and the learned
// score. Staff only: the run page is a staff page, and the vendor never sees any of it.
function FileTraces({ a }) {
  if (a.error) return <div className="scan-facts"><p className="muted small">File traces could not be read.</p></div>
  const sig = SIGNATURE[a.signature?.status]
  const model = a.model || {}
  return (
    <div className="scan-facts">
      <p className="scan-title">The file itself</p>
      <p className="small">
        Digital signature:{' '}
        {sig ? <b className={sig[0]}>{sig[1]}</b> : <span className="muted">none (normal for a scan)</span>}
        {a.signature?.signer && <span className="muted"> ({a.signature.signer})</span>}
      </p>
      <p className="small">
        Made with:{' '}
        {a.editors?.length ? <b className="bad">{a.editors.join(', ')}</b> : <span>{a.producer || 'not stated'}</span>}
        {a.saved_again > 1 && <b className="bad"> · saved {a.saved_again} times</b>}
      </p>
      {a.reused_by?.length > 0 && (
        <p className="small"><b className="bad">Also sent by another applicant</b> <span className="muted">(run {a.reused_by.join(', ')})</span></p>
      )}
      {model.chance != null && (
        <Meter label={model.status === 'shadow' ? 'Learned authenticity score (shadow, changes nothing)' : 'Learned authenticity score'}
               value={model.chance} bad={model.flagged}
               note={model.reasons?.length ? model.reasons.join(', ') : 'nothing stands out'} />
      )}
    </div>
  )
}

function Meter({ label, value, bad, note }) {
  return (
    <div className="meter">
      <div className="meter-head small"><span>{label}</span><b className={bad ? 'bad' : 'good'}>{PERCENT(value)}</b></div>
      <div className="meter-track"><span className={bad ? 'meter-fill bad-bg' : 'meter-fill'} style={{ width: PERCENT(value) }} /></div>
      {note && <p className="muted small">{note}</p>}
    </div>
  )
}

function RiskPanel({ risk }) {
  if (!risk) return null
  return (
    <div className={`risk risk-${risk.band}`}>
      <div className="risk-head">
        <h3>Risk score</h3>
        <span className={`band band-${risk.band}`}>{risk.band} risk</span>
      </div>
      <p>
        <b>{PERCENT(risk.chance)}</b> chance a reviewer finds a real problem with this vendor, against{' '}
        {PERCENT(risk.base_rate)} for an average vendor.
      </p>
      {risk.reasons.length > 0 ? (
        <ul>{risk.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
      ) : <p className="muted small">Nothing about this vendor raises the score much.</p>}
      <p className="muted small">
        From the {risk.model === 'lightgbm' ? 'LightGBM' : 'logistic regression'} model{risk.fallback ? ' (fallback)' : ''},
        trained on past onboardings. It orders the review queue; it never changes the decision.
      </p>
    </div>
  )
}

const RESULT_ORDER = { failed: 0, review: 1, warning: 2, passed: 3, skipped: 4 }

export function CheckList({ checks }) {
  if (!checks.length) return null
  const sorted = [...checks].sort((a, b) => RESULT_ORDER[a.result] - RESULT_ORDER[b.result])
  return (
    <ul className="checks">
      {sorted.map((c) => {
        const tone = c.result === 'failed' ? (c.severity === 'blocker' ? 'rejected' : 'vendor') : c.result
        return (
          <li key={c.id} className={`check r-${tone}`}>
            <span className="check-icon" aria-hidden="true">
              {{ passed: '✓', rejected: '✕', vendor: '!', review: '?', warning: '!', skipped: '–' }[tone]}
            </span>
            <div>
              <p className="check-title">
                {c.title}
                <span className="check-result">{resultText(c)}</span>
              </p>
              {c.reason && <p className="check-reason">{c.reason}</p>}
              {/* The vendor's own note (M3): free text, so it is quoted apart from our words and never in the reason. */}
              {c.id?.startsWith('vendor_asked_review:') && c.evidence?.note && (
                <figure className="vendor-words">
                  <figcaption>Vendor's words (not checked by the app)</figcaption>
                  <blockquote>{c.evidence.note}</blockquote>
                </figure>
              )}
              {c.request && <p className="check-request">We ask the vendor: {c.request}</p>}
            </div>
          </li>
        )
      })}
    </ul>
  )
}

function resultText(c) {
  if (c.result === 'failed') return c.severity === 'blocker' ? 'Hard stop' : 'Vendor must fix'
  return { passed: 'Passed', review: 'Needs a person', warning: 'Note', skipped: 'Skipped' }[c.result]
}
