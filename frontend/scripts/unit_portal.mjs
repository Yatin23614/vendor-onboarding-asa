// Node checks without a browser: the plain 413 and 429 messages, the correction patch shape and the format hints.
//   node frontend/scripts/unit_portal.mjs
import { request } from '../src/api.js'
import { buildPatch, correctionHint, FIELDS, fieldsFor, slot, slotOfPath } from '../src/pages/portal/patch.js'
import { MOODS } from '../src/pet/usePet.js'
import { changeCountry, documentSlots, fromSubmission, missing, requiredDocuments, requiredKeys, summary, toSubmission } from '../src/pages/portal/steps.js'
import { accountLengthHint, formatProblem, formatProblems } from '../src/formats.js'
import { IFSC_UNKNOWN, ifscLookup, ifscMessage } from '../src/components/ifscLookup.js'
import { announce, attentionList, CHECK_TIMEOUT_MS, checkWithRetry, documentReviews, needsLook, readAnswer, withdrawals } from '../src/pages/portal/docCheck.js'
let bad = 0
const check = (name, ok, detail = '') => { console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}${ok ? '' : ' ' + detail}`); if (!ok) bad++ }
const answer = (status, body, json = true) => async () => ({ ok: false, status, headers: { get: () => null }, json: async () => { if (!json) throw new Error('not json'); return body } })
const message = async (fetchFn) => { globalThis.fetch = fetchFn; try { await request('/x', { method: 'POST' }); return '' } catch (e) { return e.message } }

check('413 without a JSON body is plain', /too large.*10 MB/.test(await message(answer(413, null, false))))
check('429 without a JSON body is plain', /sent a lot today/.test(await message(answer(429, null, false))))
check('the server text wins when there is one', (await message(answer(413, { detail: 'This upload is too large.' }))) === 'This upload is too large.')
check('other statuses keep the generic text', (await message(answer(500, null, false))) === 'Request failed (500)')

const patch = buildPatch({ 'company.legal_name': ' Acme Ltd ', 'company.address.city': 'Pune', 'bank.ifsc': '', '.category': 'goods', '.annual_spend_usd': '1200' })
check('patch holds only filled fields, nested', JSON.stringify(patch) === JSON.stringify({ company: { legal_name: 'Acme Ltd', address: { city: 'Pune' } }, category: 'goods', annual_spend_usd: 1200 }), JSON.stringify(patch))
check('an empty correction is an empty patch', Object.keys(buildPatch({})).length === 0)
check('Pip knows the thinking mood the server gives fallback answers', MOODS.includes('thinking'))

// Format hints (walkthrough 2): the values that used to reach "Check and send" now get a hint; good ones don't.
const typos = { tax_id: 'BADTAX', pan: '123', account_number: 'abc', ifsc: 'xx', email: 'not-an-email', phone: 'abc-phone' }
for (const [key, value] of Object.entries(typos)) check(`a hint for ${key} "${value}"`, !!formatProblem(key, value))
const good = { tax_id: '27AAPCB1234F1ZU', pan: 'AAPCB1234F', account_number: '123456789', ifsc: 'SFHB0001234', email: 'a@b.example', phone: '+91 98200 11223' }
check('no hint for good values', Object.keys(formatProblems(Object.keys(good), good)).length === 0,
  JSON.stringify(formatProblems(Object.keys(good), good)))
check('an empty value is left to Required', formatProblem('tax_id', '  ') === null)
check('a PAN typed as the GSTIN says so', /your PAN, not your GSTIN/.test(formatProblem('tax_id', 'AAPCB1234F') || ''), formatProblem('tax_id', 'AAPCB1234F'))
check('a CIN typed as the GSTIN says so', /\(CIN\), not your GSTIN/.test(formatProblem('tax_id', 'U63030MH2019PTC324519') || ''))
check('a German VAT ID typed for an Indian company names its country', /This tax ID is from Germany\. As a company registered in India, please give your GSTIN/.test(formatProblem('tax_id', 'DE135792460', 'IN') || ''), formatProblem('tax_id', 'DE135792460', 'IN'))
check('an account number must be 9 to 18 digits', /9 to 18 digits/.test(formatProblem('account_number', '12345678') || '')
  && formatProblem('account_number', '123456789012345678') === null && !!formatProblem('account_number', '1234567890123456789'))
check('an Indian form has no IBAN, sort code, routing or company-number rule', ['iban', 'sort_code', 'routing_number', 'registration_number']
  .every((k) => formatProblem(k, 'anything', 'IN') === null))
// Other countries (ADR-0011): their own tax ID and bank rules, and no PAN or IFSC rule.
check('a US EIN is fine for a US company', formatProblem('tax_id', '12-3456789', 'US') === null)
check('a GSTIN for a US company names India', /is from India\. As a company registered in the United States, please give your EIN/.test(formatProblem('tax_id', '27AAPCB4821K1ZC', 'US') || ''), formatProblem('tax_id', '27AAPCB4821K1ZC', 'US'))
check('a UK VAT typo gets the UK words', /This UK VAT number has a typing mistake/.test(formatProblem('tax_id', 'GB123456789', 'GB') || ''), formatProblem('tax_id', 'GB123456789', 'GB'))
check('a German IBAN with a wrong check digit gets a hint', /check digits/.test(formatProblem('iban', 'DE44500105175407324932', 'DE') || ''))
check('a good German IBAN has no hint', formatProblem('iban', 'DE44 5001 0517 5407 3249 31', 'DE') === null)
check('a routing number typo gets a hint', !!formatProblem('routing_number', '071000014', 'US') && formatProblem('routing_number', '071000013', 'US') === null)
check('a UK account number is 8 digits', !!formatProblem('account_number', '1234567', 'GB') && formatProblem('account_number', '12345678', 'GB') === null)
check('no PAN or IFSC rule outside India', formatProblem('pan', 'x', 'DE') === null && formatProblem('ifsc', 'x', 'US') === null)
check('a UK company number is checked only for the UK', !!formatProblem('registration_number', '123', 'GB') && formatProblem('registration_number', '123', 'DE') === null)
// The correction form (walkthrough 13): the server's asked_fields paths name real slots, with the first form's hints.
check('asked paths become form slots', slotOfPath('tax.tax_id') === 'tax.tax_id' && slotOfPath('category') === '.category'
  && slotOfPath('company.address.state') === 'company.address.state')
const slots = new Set(FIELDS.map(([g, k]) => slot(g, k)))
check('every slot of a path is a field', ['tax.tax_id', 'category', 'annual_spend_usd', 'bank.account_holder'].every((p) => slots.has(slotOfPath(p))))
check('a GSTIN typo gets a hint', /GSTIN/.test(correctionHint('tax', 'tax_id', '27AAPCB1234F1ZX') || ''))
check('an IFSC typo gets a hint', !!correctionHint('bank', 'ifsc', 'xx'))
check('a bad email gets a hint', !!correctionHint('contact', 'email', 'not-an-email'))
check('no hint for a field with no format', correctionHint('company', 'city', '!!') === null)
check('no hint for an empty value', correctionHint('tax', 'pan', '') === null)
const slotsOf = (country) => new Set(fieldsFor(country).map(([g, k]) => slot(g, k)))
check('an Indian correction form has only Indian bank fields', !slotsOf('IN').has('bank.iban') && !slotsOf('IN').has('bank.sort_code')
  && !slotsOf('IN').has('bank.routing_number') && !slotsOf('IN').has('bank.swift') && slotsOf('IN').has('bank.ifsc') && slotsOf('IN').has('tax.pan'))
check('a German correction form has IBAN and BIC, no IFSC or PAN', slotsOf('DE').has('bank.iban') && slotsOf('DE').has('bank.swift')
  && !slotsOf('DE').has('bank.ifsc') && !slotsOf('DE').has('tax.pan') && !slotsOf('DE').has('bank.account_number'))
check('a UK correction form has the company number and sort code', slotsOf('GB').has('company.registration_number') && slotsOf('GB').has('bank.sort_code'))
check('a run with no country is corrected as an Indian one', JSON.stringify(fieldsFor(null)) === JSON.stringify(fieldsFor('IN')))
check('the tax ID is named as its country names it', fieldsFor('US').find(([, k]) => k === 'tax_id')[2] === 'EIN'
  && fieldsFor('IN').find(([, k]) => k === 'tax_id')[2] === 'GSTIN')
check('a UK VAT typo in a correction gets the UK words', /UK VAT number/.test(correctionHint('tax', 'tax_id', 'GB123456789', 'GB') || ''))

// The live document check (ADR-0008): only a well-formed answer counts; anything else is a quiet "couldn't check".
check('a good answer is kept', JSON.stringify(readAnswer({ status: 'ok', reasons: [] })) === JSON.stringify({ state: 'done', status: 'ok', reasons: [] }))
check('an unknown status is unavailable, never a blocker', readAnswer({ status: 'approved', reasons: [] }).state === 'unavailable')
check('no body is unavailable', readAnswer(null).state === 'unavailable')
const attention = readAnswer({ status: 'needs_attention', reasons: [{ code: 'wrong_type', text: 'Not that kind.', extra: 'x' }] })
check('reasons keep only code and text', JSON.stringify(attention.reasons) === JSON.stringify([{ code: 'wrong_type', text: 'Not that kind.' }]))
check('ok needs no look; attention does', !needsLook(readAnswer({ status: 'ok', reasons: [] })) && needsLook(attention) && !needsLook({ state: 'checking' }))
check('the announcement names the slot and the reason', announce('bank_letter', attention) === 'Bank letter or cancelled cheque: This file may need a second look. Not that kind.')
check('an unavailable check is announced as a plain note', /still send it/.test(announce('bank_letter', { state: 'unavailable' })))
const pdf = { name: 'a.pdf' }
check('a review request is sent for an attached file only', JSON.stringify(documentReviews({ bank_letter: { note: '' }, tax_certificate: { note: 'x' } }, { bank_letter: pdf }))
  === JSON.stringify({ bank_letter: { review_requested: true } }))
check('a note is tidied and capped at 300', documentReviews({ bank_letter: { note: '  faint   stamp ' + 'y'.repeat(400) } }, { bank_letter: pdf }).bank_letter.note.length === 300
  && documentReviews({ bank_letter: { note: ' faint\n stamp ' } }, { bank_letter: pdf }).bank_letter.note === 'faint stamp')
check('an unknown slot is never sent', Object.keys(documentReviews({ passport: { note: '' } }, { passport: pdf })).length === 0)
const list = attentionList({ bank_letter: pdf, tax_certificate: pdf }, { bank_letter: attention, tax_certificate: readAnswer({ status: 'ok', reasons: [] }) }, { bank_letter: { note: '' } })
check('the review page lists only files that need a look, with the choice', list.length === 1 && list[0].doc === 'bank_letter' && /asked a person/.test(list[0].choice))
check('a kept file says it is checked again', /check it again/.test(attentionList({ bank_letter: pdf }, { bank_letter: attention }, {})[0].choice))
const pending = attentionList({ bank_letter: pdf, tax_certificate: pdf }, { bank_letter: { state: 'checking' }, tax_certificate: { state: 'unavailable' } }, {})
check('Check and send names files still being checked or not checked (M4)', pending.length === 2 && pending.every((p) => p.pending)
  && /Still being checked/.test(pending.find((p) => p.doc === 'bank_letter').choice) && /couldn't check/.test(pending.find((p) => p.doc === 'tax_certificate').choice))
check('a withdrawn request on a kept file is sent as false (M1)', JSON.stringify(withdrawals(['bank_letter', 'tax_certificate'], { bank_letter: true }, {}))
  === JSON.stringify({ bank_letter: { review_requested: false } }))
check('a withdrawal on a replaced file is left to the server', Object.keys(withdrawals(['bank_letter'], { bank_letter: true }, { bank_letter: pdf })).length === 0)
check('the client gives up on a check after 30 s at most (I4)', CHECK_TIMEOUT_MS > 20000 && CHECK_TIMEOUT_MS <= 30000)
{
  const busy = Object.assign(new Error('busy'), { status: 429 })
  let calls = 0
  const flaky = async () => { if (calls++ < 2) throw busy; return { status: 'ok', reasons: [] } }
  const noWait = async () => {}
  check('a 429 is retried, then the answer is kept', (await checkWithRetry(flaky, new AbortController().signal, noWait)).status === 'ok' && calls === 3)
  calls = -10
  const always = async () => { calls++; throw busy }
  const tries = await checkWithRetry(always, new AbortController().signal, noWait).then(() => 'answered', (e) => e.status)
  check('retries stop after a few tries', tries === 429 && calls === -7)
  const other = Object.assign(new Error('x'), { status: 500 })
  let n = 0
  await checkWithRetry(async () => { n++; throw other }, new AbortController().signal, noWait).catch(() => null)
  check('other errors are not retried', n === 1)
  const ctl = new AbortController(); ctl.abort(); let m = 0
  await checkWithRetry(async () => { m++; throw busy }, ctl.signal, noWait).catch(() => null)
  check('an aborted check is not retried', m === 1)
}
// IFSC auto-fill (ADR-0010): debounced, stale answers dropped, a refusal lets the vendor type the bank name.
{
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
  const asked = []
  const seen = []
  const fetcher = async (code, signal) => {
    asked.push(code)
    await sleep(code === 'SFHB0000123' ? 40 : 5)
    if (signal.aborted) { const e = new Error('aborted'); e.name = 'AbortError'; throw e }
    if (code === 'BUSY0000001') { const e = new Error('limit'); e.status = 429; throw e }
    if (code.endsWith('000')) return { status: 'not_found', message: "We couldn't find this IFSC code. Check it and try again." }
    return { status: 'found', bank: 'Saffron Harbour Bank', branch: 'Example Branch', city: 'Mumbai', state: 'Maharashtra' }
  }
  const l = ifscLookup(fetcher, { delay: 10 })
  const done = (r) => seen.push(r)
  l.update('SFHB', done); l.update('SFHB00', done); l.update('sfhb0000456', done)
  await sleep(40)
  check('a half-typed code is not sent', asked.length === 1 && asked[0] === 'SFHB0000456', JSON.stringify(asked))
  check('the bank comes back', seen.at(-1)?.status === 'found' && seen.at(-1).bank === 'Saffron Harbour Bank' && seen.at(-1).code === 'SFHB0000456')
  check('the live line names bank and branch', ifscMessage(seen.at(-1)) === 'Bank found: Saffron Harbour Bank, Example Branch, Mumbai.', ifscMessage(seen.at(-1)))
  check('checking is never read out', ifscMessage({ status: 'checking' }) === '' && ifscMessage(null) === '')
  seen.length = 0
  l.update('SFHB0000123', done)        // slow
  await sleep(15)
  l.update('SFHB0000789', done)        // replaces it before it answers
  await sleep(60)
  check('a stale answer is never shown', seen.filter((r) => r.status !== 'checking').map((r) => r.code).join() === 'SFHB0000789',
    JSON.stringify(seen))
  seen.length = 0
  l.update('SFHB0001000', done); await sleep(30)
  check('not found has the plain message', ifscMessage(seen.at(-1)) === "We couldn't find this IFSC code. Check it and try again.")
  seen.length = 0
  l.update('BUSY0000001', done); await sleep(30)
  check('a refusal lets the vendor type the bank name', seen.at(-1)?.status === 'unknown' && ifscMessage(seen.at(-1)) === IFSC_UNKNOWN)
  seen.length = 0
  const sent = asked.length
  l.update('SFHB000045/', done); await sleep(30)
  check('a short code with a slash is never sent', seen.at(-1)?.status === 'idle' && asked.length === sent)
  l.update('XX', done)
  check('a bad code goes back to idle at once', seen.at(-1)?.status === 'idle')
  const before = asked.length
  l.update('SFHB0000456', done); l.stop(); await sleep(30)
  check('stopping cancels a pending lookup', asked.length === before)
  const odd = ifscLookup(async () => ({ status: 'found' }), { delay: 1 })
  const got = []
  odd.update('SFHB0000456', (r) => got.push(r)); await sleep(20)
  check('an answer without a bank counts as unknown', got.at(-1)?.status === 'unknown')
}
{
  const table = { SFHB: [14] }
  check('the account length hint shows for a known bank', /14 digits/.test(accountLengthHint('SFHB0000456', '502000998877', table) || ''))
  check('no length hint for the right length, an unknown bank or a bad number',
    accountLengthHint('SFHB0000456', '50200099887766', table) === null && accountLengthHint('DKHB0004271', '502000998877', table) === null
    && accountLengthHint('SFHB0000456', '12345678', table) === null)
  check('the length hint never blocks a step', formatProblem('account_number', '502000998877') === null)
}
// Choosing the country (ADR-0011): it comes first, it is required, and changing it clears what differs by country.
check('the country is required on the company step', requiredKeys('company', {})[0] === 'country'
  && missing('company', { legal_name: 'A' }, {}).country === 'Required')
const indian = { country: 'IN', legal_name: 'Acme', entity_type: 'company', tax_id: '27AAPCB1234F1ZU', pan: 'AAPCB1234F',
  account_holder: 'Acme', account_number: '123456789', ifsc: 'SFHB0001234', bank_name: 'Some Bank', city: 'Pune' }
const switched = changeCountry(indian, 'DE')
check('switching country clears the tax and bank fields', ['tax_id', 'pan', 'account_number', 'ifsc', 'bank_name'].every((k) => !(k in switched.form))
  && switched.form.country === 'DE', JSON.stringify(switched.form))
check('switching country keeps the shared fields', switched.form.legal_name === 'Acme' && switched.form.city === 'Pune'
  && switched.form.account_holder === 'Acme')
check('switching country says what was cleared', ['tax_id', 'pan', 'account_number', 'ifsc', 'bank_name'].every((k) => switched.cleared.includes(k))
  && !switched.cleared.includes('legal_name'))
check('choosing the same country clears nothing', changeCountry(indian, 'IN').form === indian && changeCountry(indian, 'IN').cleared.length === 0)
check('the first choice clears nothing typed', changeCountry({ legal_name: 'Acme' }, 'US').cleared.length === 0)
check('a German bank step needs the IBAN, not an IFSC', JSON.stringify(requiredKeys('bank', { country: 'DE' })) === JSON.stringify(['account_holder', 'iban']))
check('a UK bank step takes an IBAN instead of account number and sort code',
  requiredKeys('bank', { country: 'GB' }).includes('sort_code') && !requiredKeys('bank', { country: 'GB', iban: 'GB29' }).includes('sort_code'))
check('a US tax step has no PAN', JSON.stringify(requiredKeys('tax', { country: 'US' })) === JSON.stringify(['tax_id']))
check('an Indian tax step has GSTIN and PAN', JSON.stringify(requiredKeys('tax', { country: 'IN' })) === JSON.stringify(['tax_id', 'pan']))
check('the documents follow the country', requiredDocuments({ country: 'DE', entity_type: 'partnership' }).includes('incorporation_certificate')
  && !requiredDocuments({ country: 'IN', entity_type: 'partnership' }).includes('incorporation_certificate'))
check('every country lists the same four slots', ['IN', 'US', 'GB', 'DE'].every((c) => documentSlots({ country: c, entity_type: 'company' }).length === 4))
const sub = toSubmission({ ...switched.form, tax_id: 'DE135792460', iban: 'DE44500105175407324931' })
check('a German submission carries only German fields', sub.company.country === 'DE' && sub.company.address.country === 'DE'
  && sub.bank.iban && !('ifsc' in sub.bank) && !('account_number' in sub.bank) && !('pan' in sub.tax), JSON.stringify(sub))
check('a draft comes back with its country', fromSubmission(sub).country === 'DE' && fromSubmission(sub).iban === 'DE44500105175407324931')
check('a draft drops a field of another country', !('ifsc' in fromSubmission({ company: { country: 'DE' }, bank: { ifsc: 'SFHB0001234', iban: 'x' } })))
check('an old draft with no country keeps no country', !('country' in fromSubmission({ company: { legal_name: 'A' } })))
const rows = summary({ country: 'US', tax_id: '12-3456789', routing_number: '071000013', account_number: '4471902266' }, {})
check('the summary names the country and its fields', rows[0].rows[0][1] === 'United States' && rows[1].rows[0][0] === 'EIN'
  && rows[2].rows.some(([k]) => k === 'ABA routing number'))
check('the summary masks an IBAN', summary({ country: 'DE', iban: 'DE44 5001 0517 5407 3249 31' }, {})[2].rows[0][1].endsWith('4931'))
check('the live check announcement uses the country\'s name for the slot', announce('bank_letter', attention, 'DE').startsWith('Bank confirmation letter'))
process.exit(bad ? 1 : 0)
