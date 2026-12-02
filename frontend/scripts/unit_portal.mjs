// Node checks without a browser: the plain 413 and 429 messages, the correction patch shape and the format hints.
//   node frontend/scripts/unit_portal.mjs
import { request } from '../src/api.js'
import { buildPatch, correctionHint, FIELDS, slot, slotOfPath } from '../src/pages/portal/patch.js'
import { MOODS } from '../src/pet/usePet.js'
import { formatProblem, formatProblems } from '../src/formats.js'
let bad = 0
const check = (name, ok, detail = '') => { console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}${ok ? '' : ' ' + detail}`); if (!ok) bad++ }
const answer = (status, body, json = true) => async () => ({ ok: false, status, headers: { get: () => null }, json: async () => { if (!json) throw new Error('not json'); return body } })
const message = async (fetchFn) => { globalThis.fetch = fetchFn; try { await request('/x', { method: 'POST' }); return '' } catch (e) { return e.message } }

check('413 without a JSON body is plain', /too large.*10 MB/.test(await message(answer(413, null, false))))
check('429 without a JSON body is plain', /sent a lot today/.test(await message(answer(429, null, false))))
check('the server text wins when there is one', (await message(answer(413, { detail: 'This upload is too large.' }))) === 'This upload is too large.')
check('other statuses keep the generic text', (await message(answer(500, null, false))) === 'Request failed (500)')

const patch = buildPatch({ 'company.legal_name': ' Acme Ltd ', 'company.address.city': 'Pune', 'bank.iban': '', '.category': 'goods', '.annual_spend_usd': '1200' })
check('patch holds only filled fields, nested', JSON.stringify(patch) === JSON.stringify({ company: { legal_name: 'Acme Ltd', address: { city: 'Pune' } }, category: 'goods', annual_spend_usd: 1200 }), JSON.stringify(patch))
check('an empty correction is an empty patch', Object.keys(buildPatch({})).length === 0)
check('Pip knows the thinking mood the server gives fallback answers', MOODS.includes('thinking'))

// Format hints (walkthrough 2): the values that used to reach "Check and send" now get a hint; good ones don't.
const typos = { tax_id: 'BADTAX', pan: '123', account_number: 'abc', ifsc: 'xx', email: 'not-an-email', phone: 'abc-phone' }
for (const [key, value] of Object.entries(typos)) check(`a hint for ${key} "${value}"`, !!formatProblem(key, value, 'IN'))
const good = { tax_id: '27AAPCB1234F1ZU', pan: 'AAPCB1234F', account_number: '123456789', ifsc: 'SFHB0001234', email: 'a@b.example', phone: '+91 98200 11223' }
check('no hint for good values', Object.keys(formatProblems(Object.keys(good), { ...good, country: 'IN' })).length === 0,
  JSON.stringify(formatProblems(Object.keys(good), { ...good, country: 'IN' })))
check('an empty value is left to Required', formatProblem('tax_id', '  ', 'IN') === null)
check('a German VAT ID typed for India says so', /from Germany/.test(formatProblem('tax_id', 'DE136695976', 'IN') || ''), formatProblem('tax_id', 'DE136695976', 'IN'))
// The correction form (walkthrough 13): the server's asked_fields paths name real slots, and hints follow the country.
check('asked paths become form slots', slotOfPath('tax.tax_id') === 'tax.tax_id' && slotOfPath('category') === '.category'
  && slotOfPath('company.address.state') === 'company.address.state')
const slots = new Set(FIELDS.map(([g, k]) => slot(g, k)))
check('every slot of a path is a field', ['tax.tax_id', 'category', 'annual_spend_usd', 'bank.account_holder'].every((p) => slots.has(slotOfPath(p))))
check('a GSTIN typo gets a hint when the country is India', /GSTIN/.test(correctionHint('tax', 'tax_id', '27AAPCB1234F1ZX', 'IN') || ''))
check('no tax ID hint without the country', correctionHint('tax', 'tax_id', '27AAPCB1234F1ZX', null) === null)
check('an IFSC typo gets a hint even without the country', !!correctionHint('bank', 'ifsc', 'xx', null))
check('a bad email gets a hint', !!correctionHint('contact', 'email', 'not-an-email', 'GB'))
check('no hint for a field with no format', correctionHint('company', 'city', '!!', 'IN') === null)
check('no hint for an empty value', correctionHint('tax', 'pan', '', 'IN') === null)
process.exit(bad ? 1 : 0)
