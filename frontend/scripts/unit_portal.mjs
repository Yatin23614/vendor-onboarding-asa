// Node checks without a browser: the plain 413 and 429 messages, and the correction patch shape.
//   node frontend/scripts/unit_portal.mjs
import { request } from '../src/api.js'
import { buildPatch } from '../src/pages/portal/patch.js'
import { MOODS } from '../src/pet/usePet.js'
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
process.exit(bad ? 1 : 0)
