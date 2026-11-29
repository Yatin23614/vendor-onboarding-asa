// Where each stage of a run stands, from the run's events: waiting, running or done, and its tone
// (ok, vendor, review, rejected) for the rail's markers.
export function stageStates(run) {
  return run.stages.map((stage, index) => {
    const started = run.events.some((e) => e.stage === stage.id && e.state === 'started')
    const done = run.events.find((e) => e.stage === stage.id && e.state === 'done')
    let tone = 'ok'
    const checks = done?.data?.checks || []
    if (stage.id === 'decision' && done?.data) {
      const d = done.data
      tone = d.status === 'approved' ? 'ok' : d.status === 'rejected' ? 'rejected' : d.pending_kind === 'internal_review' ? 'review' : 'vendor'
    } else if (checks.some((c) => c.result === 'failed' && c.severity === 'blocker')) tone = 'rejected'
    else if (checks.some((c) => c.result === 'failed')) tone = 'vendor'
    else if (checks.some((c) => c.result === 'review')) tone = 'review'
    return { ...stage, index, state: done ? 'done' : started ? 'running' : 'waiting', tone, summary: done?.summary, data: done?.data }
  })
}

export function mark(tone) {
  return { ok: '✓', vendor: '!', review: '?', rejected: '✕' }[tone]
}
