import { useEffect, useState } from 'react'
import { api } from '../api.js'

const SHOWN_METRICS = {
  local_first_reading: [['scenarios_identical', 'Same decisions as the LLM first', 'text'], ['documents_read_locally', 'Documents read without the LLM', 'text'], ['why_the_llm_was_asked', 'Why the LLM was asked', 'reasons']],
  scan_quality: [['held_out_accuracy', 'Right on documents it never saw', 'pct'], ['worst_clean_chance', 'Highest score given to a clear scan', 'pct'], ['best_spoiled_chance', 'Lowest score given to a spoiled scan', 'pct']],
  scan_forgery: [['held_out_caught', 'Edits caught (unseen documents)', 'pct'], ['held_out_false_flags', 'Genuine scans wrongly flagged', 'pct']],
  names: [['f1', 'F1 on labelled pairs', 'num'], ['cross_script_accuracy', 'Right on pairs across scripts', 'pct']],
  vendor_risk: [['auc', 'AUC on later months it never saw', 'num'], ['top_decile_problem_rate', 'Problem rate in its riskiest tenth', 'pct'], ['base_rate', 'Problem rate overall', 'pct']],
  vendor_risk_challenger: [['auc', 'AUC on later months it never saw', 'num'], ['bootstrap_win_share', 'Beat the live model in this share of resamples', 'pct']],
  follow_up_timing: [['vendor_reply_median_days', 'Typical vendor reply (days)', 'num'], ['review_median_days', 'Typical review (days)', 'num']],
}

export default function Models() {
  const [models, setModels] = useState(null)
  const [error, setError] = useState(null)
  useEffect(() => { api.models().then(setModels).catch((e) => setError(e.message)) }, [])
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
        {models.map((m) => (
          <article key={m.name} className="model">
            <header>
              <h2>{m.title}</h2>
              <span className={`status status-${m.status}`}>{m.status === 'live' ? 'Live' : m.status === 'shadow' ? 'In shadow' : 'Off'}</span>
            </header>
            <p>{m.purpose}</p>
            <p className="allowed"><b>Allowed to:</b> {m.allowed_to}</p>
            <dl className="facts compact">
              <dt>Kind</dt><dd>{m.kind.replaceAll('_', ' ')}</dd>
              <dt>Learned from</dt><dd>{m.trained_on}</dd>
              {(SHOWN_METRICS[m.name] || []).filter(([k]) => m.metrics[k] != null).map(([k, label, kind]) => (
                <Metric key={k} label={label} value={m.metrics[k]} kind={kind} />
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
                    {m.drift.label === 'not enough data'
                      ? `Not enough live runs yet (${m.drift.rows} of 30) to compare with the training data`
                      : `${m.drift.label} (PSI ${m.drift.psi} over ${m.drift.rows} runs)`}
                  </dd>
                </>
              )}
              <dt>Trained</dt><dd>{m.trained_at}</dd>
            </dl>
          </article>
        ))}
      </div>
    </div>
  )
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
