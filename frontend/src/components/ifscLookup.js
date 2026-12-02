// The IFSC auto-fill (ADR-0010): once the IFSC box holds a well-formed code, ask the server which bank and branch
// it belongs to, so the vendor doesn't type the bank name. Plain JavaScript (no React) so node can test it.
// Debounced; a newer code aborts the request for an older one, and a stale answer is never shown.
import { VALIDATORS } from '../formats.js'

export const IFSC_DELAY_MS = 350
export const IFSC_UNKNOWN = "We couldn't check this IFSC code just now. You can type your bank name instead."
const clean = (raw) => (raw || '').toString().replace(/[\s\-./]/g, '').toUpperCase()

// `fetcher(code, signal)` resolves to the server's answer: {status: 'found', bank, branch, city, state} or
// {status: 'not_found' | 'unknown', message}. `done(result)` gets {status: 'idle'} for a code that isn't
// well formed yet, {status: 'checking'} while asking, then the answer (with the code it is for).
export function ifscLookup(fetcher, { delay = IFSC_DELAY_MS } = {}) {
  let timer = null
  let controller = null
  let last
  const cancel = () => { clearTimeout(timer); timer = null; controller?.abort(); controller = null }
  return {
    update(raw, done) {
      const code = clean(raw)
      if (code === last) return
      last = code
      cancel()
      if (!code || VALIDATORS.ifsc(code)) { done({ status: 'idle' }); return }
      timer = setTimeout(async () => {
        const mine = new AbortController()
        controller = mine
        done({ status: 'checking', code })
        let result
        try {
          const answer = await fetcher(code, mine.signal)
          result = answer && ['found', 'not_found', 'unknown'].includes(answer.status) && (answer.status !== 'found' || answer.bank)
            ? answer : { status: 'unknown', message: IFSC_UNKNOWN }
        } catch (error) {
          if (mine.signal.aborted || error?.name === 'AbortError') return
          result = { status: 'unknown', message: IFSC_UNKNOWN } // a refusal (429) or a network error: let them type it
        }
        if (mine.signal.aborted || controller !== mine) return
        controller = null
        done({ ...result, code })
      }, delay)
    },
    stop() { cancel(); last = undefined },
  }
}

// The one line the narrow live region reads out: only final answers, never "checking".
export function ifscMessage(result) {
  if (!result) return ''
  if (result.status === 'found') {
    return `Bank found: ${[result.bank, result.branch, result.city].filter(Boolean).join(', ')}.`
  }
  if (result.status === 'not_found' || result.status === 'unknown') return result.message || IFSC_UNKNOWN
  return ''
}
