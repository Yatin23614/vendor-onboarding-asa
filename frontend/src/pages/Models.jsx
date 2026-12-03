import { useEffect, useState } from 'react'
import { api, when } from '../api.js'
import { can, useAuth } from '../auth.jsx'
import useTitle from '../useTitle.js'

const pick = (metrics, path) => path.split('.').reduce((o, k) => (o == null ? o : o[k]), metrics)

const SHOWN_METRICS = {
  local_first_reading: [['scenarios_identical', 'Same decisions as the LLM first', 'text'], ['documents_read_locally', 'Documents read without the LLM', 'text'], ['why_the_llm_was_asked', 'Why the LLM was asked', 'reasons']],
  scan_quality: [['held_out_accuracy', 'Right on documents it never saw', 'pct'], ['worst_clean_chance', 'Highest score given to a clear scan', 'pct'], ['best_spoiled_chance', 'Lowest score given to a spoiled scan', 'pct']],
  scan_forgery: [['held_out_caught', 'Edits caught (unseen documents)', 'pct'], ['held_out_false_flags', 'Genuine scans wrongly flagged', 'pct']],
  names: [['f1', 'F1 on labelled pairs', 'num'], ['cross_script_accuracy', 'Right on pairs across scripts', 'pct']],
  vendor_risk: [['auc', 'AUC on later months it never saw', 'num'], ['top_decile_problem_rate', 'Problem rate in its riskiest tenth', 'pct'], ['base_rate', 'Problem rate overall', 'pct']],
  vendor_risk_challenger: [['auc', 'AUC on later months it never saw', 'num'], ['bootstrap_win_share', 'Beat the live model in this share of resamples', 'pct']],
  pet_problem_spotter: [['worst_step_auc', 'AUC on forms built from sample vendors it never saw', 'num'], ['worst_step_logistic_auc', 'Same for a simple logistic baseline', 'num']],
  pet_intent_router: [['held_out_accuracy', 'Right on questions written separately', 'pct'], ['macro_f1', 'Macro-F1 on those questions', 'num'], ['baseline.centroid_accuracy', 'Nearest-centroid baseline, right on the same questions', 'pct'], ['baseline.majority_accuracy', 'Always guessing one intent, right on the same questions', 'pct']],
  follow_up_timing: [['vendor_reply_median_days', 'Typical vendor reply (days)', 'num'], ['review_median_days', 'Typical review (days)', 'num']],
}

export default function Models() {
  useTitle('Models')
  const [models, setModels] = useState(null)
  const [llm, setLlm] = useState(null)
  const [error, setError] = useState(null)
  const [outside, setOutside] = useState(null)
  const { user } = useAuth()
  const admin = can(user, 'admin')
  useEffect(() => {
    api.models().then(setModels).catch((e) => setError(e.message))
    api.llm().then(setLlm).catch(() => setLlm(null))  // the cards still show if this fails
    if (admin) api.verifiers().then(setOutside).catch(() => setOutside(null))
  }, [admin])
  if (error) return <p className="empty">Couldn't load the models: {error}</p>
  if (!models) return <p className="empty">Loading…</p>

  return (
    <div className="page narrow">
      <h1>Models</h1>
      <p className="lede">
        The learned parts of the process. Each one can flag, rank or ask a person to look. None of them can approve or
        reject a vendor: the rules do that, so every decision can be traced to a rule.
      </p>
      <div className="models">
        {llm && <LlmReader h={llm} />}
        {admin && outside && <OutsideChecks v={outside} />}
        {models.map((m) => (
          <article key={m.name} className="model">
            <header>
              <h2>{m.title}</h2>
              <span className={`status status-${m.status}`}>{m.status === 'live' ? 'Live' : m.status === 'shadow' ? 'In shadow' : 'Off'}</span>
            </header>
            <p>{m.purpose}</p>
            <p className="allowed"><b>Allowed to:</b> {m.allowed_to}</p>
            {/* The numbers are long; closed by default so the page stays short on a phone. */}
            <details className="model-more">
            <summary>Numbers, training and drift</summary>
            <dl className="facts compact">
              <dt>Kind</dt><dd>{m.kind.replaceAll('_', ' ')}</dd>
              <dt>Learned from</dt><dd>{m.trained_on}</dd>
              {(SHOWN_METRICS[m.name] || []).filter(([k]) => pick(m.metrics, k) != null).map(([k, label, kind]) => (
                <Metric key={k} label={label} value={pick(m.metrics, k)} kind={kind} />
              ))}
              {m.shadow && (
                <>
                  <dt>Shadow challenger</dt>
                  <dd>{m.shadow.runs ? `Agrees with the live model on ${Math.round(m.shadow.agreement * 100)}% of ${m.shadow.runs} runs (within 5 points)` : 'No runs scored yet'}</dd>
                </>
              )}
              {m.drift && (
                <>
                  <dt>Drift</dt>
                  <dd>
                    <DriftText d={m.drift} />
                  </dd>
                </>
              )}
              <dt>Trained</dt><dd>{m.trained_at}</dd>
            </dl>
            </details>
          </article>
        ))}
      </div>
    </div>
  )
}

const OUTSIDE_OUTCOME = { confirmed: 'Confirmed', not_found: 'No record', unknown: "Couldn't reach" }

// The free official services the risk stage asks. Admins only: the server refuses everyone else.
function OutsideChecks({ v }) {
  return (
    <article className="model" id="outside-checks">
      <header>
        <h2>Outside checks</h2>
        <span className={`status status-${v.mode === 'off' ? 'off' : 'live'}`}>{v.mode === 'off' ? 'Off' : v.mode === 'fake' ? 'Test answers' : 'On'}</span>
      </header>
      <p>
        Free official registers: EU VIES for German VAT IDs, Companies House for UK company numbers, the IFSC directory
        for Indian bank branches, and GLEIF for the optional LEI. They only report facts: a miss
        or an outage sends the vendor to a reviewer, it never rejects anyone.
      </p>
      <div className="runs">
      <table>
        <thead><tr><th>Service</th><th>Last outcome</th><th>When</th></tr></thead>
        <tbody>
          {v.services.map((s) => (
            <tr key={s.service}>
              <td>{s.label}</td>
              <td>{s.outcome ? OUTSIDE_OUTCOME[s.outcome] || s.outcome : 'Not used yet'}</td>
              <td>{s.at ? when(s.at) : '–'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>
    </article>
  )
}

const LLM_STATUS = {
  healthy: ['Healthy', 'live'], degraded: ['Some calls failing', 'degraded'], failing: ['Failing', 'failing'],
  paused: ['Paused', 'failing'],
  'no calls yet': ['No calls yet', 'off'],
}
const OUTCOME_WORDS = {
  rate_limited: 'rate limited', server_error: 'server error', client_error: 'refused (key or request)',
  timeout: 'timed out', network: 'network error', bad_answer: 'answer not JSON', unusable: 'unknown document type',
}

function LlmReader({ h }) {
  const [label, tone] = LLM_STATUS[h.status] || [h.status, 'off']
  const failures = Object.entries(h.failures_by_outcome).map(([k, n]) => `${OUTCOME_WORDS[k] || k} (${n})`).join('; ')
  return (
    <article className="model">
      <header>
        <h2>LLM reader</h2>
        <span className={`status status-${tone}`}>{label}</span>
      </header>
      <p>
        Reads the documents that the local readers can't confirm. When a call fails, the run carries on with the local
        reader, so a vendor never sees it. This is where it shows.
      </p>
      <dl className="facts compact">
        {h.breaker?.paused && (
          <><dt>Paused</dt><dd>After {h.breaker.failed_in_a_row} failed calls in a row ({h.breaker.last_problem}). Documents are read locally; one call is tried again in {h.breaker.seconds_left} s.</dd></>
        )}
        <dt>Calls, last {h.days} days</dt>
        <dd>{h.calls ? `${h.calls} (${Math.round((1 - h.failure_rate) * 1000) / 10}% answered)` : 'None yet'}</dd>
        {h.recent.calls > 0 && (<><dt>Latest {h.recent.calls} calls</dt><dd>{h.recent.failures} failed</dd></>)}
        {failures && (<><dt>Why calls failed</dt><dd>{failures}</dd></>)}
        {h.retried_calls > 0 && (<><dt>Needed a retry</dt><dd>{h.retried_calls}</dd></>)}
        {h.median_ms != null && (<><dt>Time per call</dt><dd>{(h.median_ms / 1000).toFixed(1)} s typical, {(h.p95_ms / 1000).toFixed(1)} s slowest 5%</dd></>)}
        {h.tokens_per_call.in != null && (<><dt>Tokens per call</dt><dd>{h.tokens_per_call.in} in, {h.tokens_per_call.out} out</dd></>)}
        <dt>Cost</dt>
        <dd>{h.cost != null ? `${h.cost} ${h.currency} (${h.cost_per_call} per call)` : 'Set VO_LLM_PRICE_IN_PER_MTOK and VO_LLM_PRICE_OUT_PER_MTOK to see it'}</dd>
        <dt>Prompt version</dt><dd>{h.current_prompt_version}</dd>
      </dl>
    </article>
  )
}

function DriftText({ d }) {
  const unit = d.unit || 'runs'
  if (d.label === 'not enough data') return `Not enough live ${unit} yet (${d.rows} of 30) to compare with the training data`
  if (d.label === 'not set up') return 'Retrain the model to start tracking this'
  const parts = [d.psi != null ? `PSI ${d.psi} over ${d.rows} ${unit}` : `${d.rows} ${unit}`]
  const unseen = Object.entries(d.outside_training || {})
  if (unseen.length) parts.push(`unlike any training page: ${unseen.map(([what, share]) => `${what} on ${Math.round(share * 100)}%`).join(', ')}`)
  if (d.set_aside_share != null) parts.push(`${Math.round(d.set_aside_share * 100)}% set aside as unreadable`)
  return `${d.label} (${parts.join('; ')})`
}

function Metric({ label, value, kind }) {
  return (
    <>
      <dt>{label}</dt>
      <dd>
        {kind === 'pct' ? `${Math.round(value * 1000) / 10}%`
          : kind === 'reasons' ? Object.entries(value).map(([why, n]) => `${why} (${n})`).join('; ')
          : value}
      </dd>
    </>
  )
}
