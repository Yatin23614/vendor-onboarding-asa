// Browser check for sign-in, route guards and role-aware navigation.
// Start the server first:
//   cd backend && VO_TODAY=2027-03-24 VO_VAR_DIR=/some/dir VO_DEMO_USERS=1 VO_COOKIE_SECURE=0 ../.venv/bin/python -m uvicorn app.main:app --port 8000
// VO_TODAY=2027-03-24 is 7 days before sample 03's insurance expiry (2027-03-31, after its correction), so that vendor sees an
// expiry notice and the staff dashboard lists it. Every sample document is still in date that day, so the runs stay Approved.
// Then: node frontend/scripts/e2e_auth.mjs   (set VO_VAR_DIR to the same folder; default backend/var)
// The vendor email is unique per run, but sign-up allows 5 accounts and 30 attempts per IP per hour (this run uses 3), and the
// "users page" block adds new.viewer@example.test, so use a fresh VO_VAR_DIR for a clean re-run.
// The Users-page vendor checks (and the vendor temporary-password check) depend on the sign-up block before them.
import { createRequire } from 'node:module'
import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
const { chromium } = createRequire(import.meta.url)('playwright')
import { safeNext } from '../src/safeNext.js'
import { docLabels } from '../src/countries.js'

// A required field's label ends in a star ("Legal company name *"): match the name with or without it, exactly.
const L = (label) => new RegExp(`^${label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}( \\*)?$`)


const BASE = process.env.BASE_URL || 'http://localhost:8000'
const here = path.dirname(fileURLToPath(import.meta.url))
const VAR = process.env.VO_VAR_DIR || path.join(here, '../../backend/var')
const PY = path.join(here, '../../.venv/bin/python')
const VENDOR_EMAIL = `new.vendor.${Date.now()}@example.test`
const failures = []
const check = (name, ok, detail = '') => {
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}${ok ? '' : ' ' + detail}`)
  if (!ok) failures.push(name)
}

const browser = await chromium.launch()
const consoleErrors = []
const strayResponses = []

// Every refused request (4xx/5xx) a page makes must be one its step expects, for example the 401 from
// /api/auth/me before signing in. `allow(status, path)` adds one; anything else fails the run.
async function newPage(viewport = { width: 1100, height: 800 }) {
  const context = await browser.newContext({ viewport })
  const page = await context.newPage()
  const expected = [[401, /^\/api\/auth\/me$/]]
  const allow = (status, pathPattern) => expected.push([status, pathPattern])
  page.on('response', (r) => {
    if (r.status() < 400) return
    const where = new URL(r.url()).pathname
    if (!expected.some(([status, pattern]) => status === r.status() && pattern.test(where))) {
      strayResponses.push(`${r.status()} ${r.request().method()} ${where}`)
    }
  })
  page.on('console', (m) => {
    // The browser logs each refused request as "status of 4xx"; the response check above judges those.
    if (m.type() === 'error' && !/status of [45]\d\d/.test(m.text())) consoleErrors.push(m.text())
  })
  page.on('pageerror', (e) => consoleErrors.push(String(e)))
  return { context, page, allow }
}

async function signIn(page, who, password = `demo-password-${who}`) {
  await page.getByLabel('Email').fill(`${who}@example.test`)
  await page.getByLabel('Password').fill(password)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
}

// safeNext, imported from the page source
check('safeNext rejects //evil', safeNext('//evil.example') === '/')
check('safeNext rejects https', safeNext('https://evil.example') === '/')
check('safeNext null', safeNext(null) === '/')
check('safeNext keeps a path', safeNext('/runs/R-1') === '/runs/R-1')
check('safeNext rejects a tab', safeNext('/\t/evil.example') === '/')
check('safeNext rejects a newline', safeNext('/runs\nx') === '/')
check('safeNext rejects a NUL', safeNext('/runs\u0000') === '/')

// a run to look at, made by the reviewer through the API
let runId
{
  const { context, page } = await newPage()
  const login = await context.request.post(`${BASE}/api/auth/login`, {
    data: { email: 'reviewer@example.test', password: 'demo-password-reviewer' },
  })
  const { csrf } = await login.json()
  const made = await context.request.post(`${BASE}/api/runs/sample/02_happy_india_scanned`, {
    headers: { 'X-CSRF-Token': csrf },
  })
  runId = (await made.json()).run_id
  await context.close()
}
check('made a run to look at', !!runId)

// Signed out -> login, then the dashboard. A run remains accessible by normal navigation.
{
  const { context, page, allow } = await newPage()
  await page.goto(`${BASE}/runs/${runId}`)
  await page.waitForURL(/\/login\?next=/)
  check('signed out lands on login with next',
    new URL(page.url()).searchParams.get('next') === `/runs/${runId}`, page.url())
  await signIn(page, 'viewer')
  await page.waitForURL(`${BASE}/`)
  check('viewer starts on the dashboard instead of the remembered run', page.url() === `${BASE}/`)
  await page.goto(`${BASE}/runs/${runId}`)

  // the outside checks: a sample run is never sent out, so the sample's IFSC gives a skipped external:ifsc row
  let detail
  for (let i = 0; i < 60; i++) {  // the run is still going when it is made in the background
    detail = await (await context.request.get(`${BASE}/api/runs/${runId}`)).json()
    if (detail.result) break
    await page.waitForTimeout(500)
  }
  const externalRow = (detail.result?.checks || []).find((c) => c.id.startsWith('external:'))
  check('a staff run shows an external: check row', externalRow?.id === 'external:ifsc' && externalRow.stage === 'risk', JSON.stringify(externalRow))
  check('a sample run skips the outside checks with a plain reason',
    externalRow?.result === 'skipped' && externalRow?.reason === 'Sample data — not checked against outside services.', JSON.stringify(externalRow))
  allow(403, /^\/api\/verifiers$/)
  check('the verifiers route is closed to a viewer', (await context.request.get(`${BASE}/api/verifiers`)).status() === 403)
  check('the IFSC lookup is closed to a viewer', (await context.request.get(`${BASE}/api/ifsc/SFHB0000456`)).status() === 403
    && (await context.request.get(`${BASE}/api/portal/ifsc/SFHB0000456`)).status() === 403)

  const nav = page.getByRole('navigation', { name: 'Main' }).first()
  check('viewer has no New submission', (await page.getByRole('link', { name: 'New submission' }).count()) === 0)
  check('viewer has no Users', (await page.getByRole('link', { name: 'Users' }).count()) === 0)
  await page.goto(`${BASE}/new`)
  await page.getByText("Your role can't open this page").waitFor()
  check('viewer on /new sees the role panel', true)
  await page.goto(`${BASE}/users`)
  await page.getByText("Your role can't open this page").waitFor()
  check('viewer on /users sees the role panel', true)

  // the menu
  await page.getByRole('button', { name: /Viewer|viewer/ }).first().click()
  check('menu has Account', (await page.getByRole('button', { name: 'Account' }).count()) === 1)
  await page.getByRole('button', { name: 'Account' }).click()
  await page.getByRole('heading', { name: 'Your account' }).waitFor()
  check('account page opens', true)

  // keyboard open, then a mouse click on Account must still land (no close on blur)
  await page.goto(`${BASE}/`)
  const trigger = page.locator('.user-button')
  await trigger.focus()
  await page.keyboard.press('Enter')
  await page.getByRole('button', { name: 'Account' }).waitFor()
  await page.getByRole('button', { name: 'Account' }).click()
  await page.waitForURL(`${BASE}/account`)
  check('keyboard-opened menu: clicking Account works', true)
  await trigger.focus()
  await page.keyboard.press('Enter')
  await page.keyboard.press('Escape')
  check('Escape closes the menu', (await page.locator('.menu').count()) === 0)
  check('Escape returns focus to the trigger', await trigger.evaluate((el) => el === document.activeElement))

  // expired session while viewing a run
  allow(401, /^\/api\//)
  await page.goto(`${BASE}/runs/${runId}`)
  await page.getByRole('heading', { level: 1 }).first().waitFor()
  execFileSync(PY, ['-c',
    `import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute('DELETE FROM sessions'); c.commit()`,
    path.join(VAR, 'vendor_onboarding.db')])
  await page.locator('.stage button:not([disabled])').first().click()
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
  await page.waitForURL(/\/login\?next=/)
  check('expired session returns to login with next',
    new URL(page.url()).searchParams.get('next') === `/runs/${runId}`, page.url())
  await context.close()
}

// reviewer and admin
{
  const { context, page } = await newPage()
  await page.goto(`${BASE}/login`)
  await signIn(page, 'reviewer')
  await page.waitForURL(`${BASE}/`)
  check('reviewer sees New submission', (await page.getByRole('link', { name: 'New submission' }).count()) >= 1)
  check('reviewer has no Users', (await page.getByRole('link', { name: 'Users' }).count()) === 0)
  await page.goto(`${BASE}/new`)
  await page.getByRole('heading', { name: 'New submission' }).waitFor()
  check('reviewer opens /new', true)
  // IFSC auto-fill on the staff form (ADR-0010; VO_VERIFIERS=fake names the sample banks)
  {
    const own = page.locator('details.own')
    if (!(await own.evaluate((d) => d.open))) await own.locator('summary').click()
    check('the staff form asks for the country first, with a star', (await page.getByLabel('Country of registration').count()) === 1
      && (await page.getByLabel(L('IFSC code')).count()) === 0)
    await page.getByLabel('Country of registration').selectOption('DE')
    check('a German staff form has IBAN and no IFSC', (await page.getByLabel(L('IBAN')).count()) === 1
      && (await page.getByLabel(L('IFSC code')).count()) === 0 && (await page.getByLabel(L('PAN')).count()) === 0)
    await page.getByLabel('Country of registration').selectOption('IN')
    await page.getByLabel(L('IFSC code')).fill('SFHB0000456')
    await page.locator('#ifsc-status', { hasText: 'Bank found' }).waitFor({ timeout: 5000 })
    const auto = page.getByLabel('Bank name (from the IFSC code)')
    check('the staff form fills the bank name from the IFSC', (await auto.inputValue()) === 'Saffron Harbour Bank'
      && (await auto.getAttribute('readonly')) !== null && (await auto.getAttribute('name')) === 'bank_name')
    await page.getByLabel(L('IFSC code')).fill('SFHB0001000')
    await page.locator('#ifsc-status', { hasText: "We couldn't find this IFSC code" }).waitFor({ timeout: 5000 })
    check('a code the directory lacks gives back a typed bank name', (await page.getByLabel(L('Bank name')).count()) === 1)
    check('the vendor route is closed to staff', (await context.request.get(`${BASE}/api/portal/ifsc/SFHB0000456`)).status() === 403)
  }
  await context.close()
}
{
  const { context, page } = await newPage()
  await page.goto(`${BASE}/login`)
  await signIn(page, 'admin')
  await page.waitForURL(`${BASE}/`)
  check('admin sees Users', (await page.getByRole('link', { name: 'Users' }).count()) >= 1)
  await page.goto(`${BASE}/users`)
  await page.getByRole('heading', { name: 'Users' }).waitFor()
  check('admin opens /users', true)
  await page.goto(`${BASE}/models`)
  await page.getByRole('heading', { name: 'Outside checks' }).waitFor()
  check('admin sees the Outside checks table on Models', (await page.getByRole('cell', { name: 'IFSC directory' }).count()) === 1
    && (await page.getByRole('cell', { name: 'EU VIES' }).count()) === 1 && (await page.getByRole('cell', { name: 'Companies House' }).count()) === 1)
  await page.goto(`${BASE}/users`)
  await page.getByRole('heading', { name: 'Users' }).waitFor()
  await page.getByRole('button', { name: /Admin|admin/ }).first().click()
  await page.getByRole('button', { name: 'Sign out' }).click()
  await page.waitForURL(/\/login/)
  check('sign out goes to login', true)
  await page.getByRole('link', { name: 'New vendor? Create an account' }).waitFor()
  check('after sign out the sign-up link is still on /login', true)
  await page.goto(`${BASE}/`)
  await page.waitForURL(/\/login\?next=/)
  check('after sign out the app is guarded', true)
  await context.close()
}

// per-user dashboard: the review queue, deciding as the signed-in person, nothing for a viewer
{
  const { context, page } = await newPage()
  await page.goto(`${BASE}/login`)
  await signIn(page, 'reviewer')
  await page.waitForURL(`${BASE}/`)
  const csrf = await page.evaluate(() => fetch('/api/auth/me').then((r) => r.json()).then((b) => b.csrf))
  const start = async () => {
    const made = await context.request.post(`${BASE}/api/runs/sample/08_edge_edited_scan`, { headers: { 'X-CSRF-Token': csrf } })
    const id = (await made.json()).run_id
    for (let i = 0; i < 60; i++) {
      const row = (await (await context.request.get(`${BASE}/api/runs`)).json()).find((r) => r.id === id)
      if (row && row.status === 'pending' && row.pending_kind === 'internal_review') return row
      await new Promise((r) => setTimeout(r, 500))
    }
    return null
  }
  const first = await start()
  const second = await start()
  check('two sample runs are waiting on review', !!first && !!second)

  await page.goto(`${BASE}/`)
  const queue = page.locator('section[aria-label="Waiting for your review"]')
  await queue.waitFor()
  check('reviewer sees "Waiting for your review"', true)
  check('the queue lists the new run', (await queue.locator(`a[href="/runs/${first.id}"]`).count()) >= 1)
  check('the queue says how long it has waited', /waiting/i.test(await queue.innerText()))

  await queue.locator(`a[href="/runs/${first.id}"]`).first().click()
  await page.getByRole('button', { name: 'Approve vendor' }).waitFor()
  check('review form has no name field', (await page.getByLabel('Your name').count()) === 0)
  check('review form says who is signed in', (await page.getByText(/Signed as/).count()) >= 1)
  await page.getByLabel('What did you check?').fill('Looked at the scan; it matches the form.')
  await page.getByRole('button', { name: 'Approve vendor' }).click()
  await page.getByText(/Decided by/).waitFor()
  check('the decision is shown as made by the account', /reviewer/i.test(await page.getByText(/Decided by/).innerText()))
  const audit = await (await context.request.get(`${BASE}/api/runs/${first.id}`)).json()
  check('audit trail names reviewer@example.test', JSON.stringify(audit).includes('reviewer@example.test'))
  await page.locator('.audit summary').click()
  check('audit trail is on the page', (await page.locator('.audit').innerText()).includes('reviewer@example.test'))

  await page.goto(`${BASE}/`)
  const mine = page.locator('section[aria-label="Your recent actions"]')
  await mine.waitFor()
  check('"Your recent actions" lists the run', (await mine.locator(`a[href="/runs/${first.id}"]`).count()) >= 1)
  check('the decided run left the queue', (await page.locator('section[aria-label="Waiting for your review"]').locator(`a[href="/runs/${first.id}"]`).count()) === 0)
  await context.close()

  const v = await newPage()
  await v.page.goto(`${BASE}/login`)
  await signIn(v.page, 'viewer')
  await v.page.waitForURL(`${BASE}/`)
  await v.page.getByRole('heading', { level: 1 }).first().waitFor()
  check('viewer sees no review queue', (await v.page.locator('section[aria-label="Waiting for your review"]').count()) === 0)
  check('viewer sees no recent actions', (await v.page.locator('section[aria-label="Your recent actions"]').count()) === 0)
  await v.page.goto(`${BASE}/runs/${second.id}`)
  await v.page.getByRole('heading', { level: 1 }).first().waitFor()
  await v.page.getByText('For the reviewer to check').waitFor()
  check('viewer sees no review form', (await v.page.getByRole('button', { name: 'Approve vendor' }).count()) === 0)
  check('viewer sees no reject button', (await v.page.getByRole('button', { name: 'Reject vendor' }).count()) === 0)
  await v.context.close()
}

// wrong password, demo fill, 380px
{
  const { context, page, allow } = await newPage({ width: 380, height: 800 })
  allow(401, /^\/api\/auth\/login$/)
  await page.goto(`${BASE}/login`)
  await signIn(page, 'viewer', 'not-the-password')
  await page.getByText('Email or password is wrong').waitFor()
  check('wrong password shows the server message', true)
  await page.getByRole('button', { name: 'Admin' }).click()
  check('demo account fills the form', (await page.getByLabel('Email').inputValue()) === 'admin@example.test')
  const over = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
  check('no horizontal scroll at 380px on /login', over <= 0, `overflow ${over}`)
  await context.close()
}

// vendor sign-up, vendor-only navigation, staff kept out of /portal, vendor rows on the Users page
{
  const { context, page, allow } = await newPage({ width: 380, height: 900 })
  allow(422, /^\/api\/auth\/signup$/)    // a short password
  await page.goto(`${BASE}/login`)
  await page.getByRole('link', { name: 'New vendor? Create an account' }).click()
  await page.waitForURL(`${BASE}/signup`)
  check('login links to sign-up', true)
  await page.getByRole('heading', { name: 'Create your vendor account' }).waitFor()
  check('sign-up shows the password rule up front',
    (await page.getByText('At least 12 characters, and not the same as your email').count()) === 1)
  check('sign-up links back to sign in', (await page.getByRole('link', { name: 'Sign in' }).count()) >= 1)
  const over = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
  check('no horizontal scroll at 380px on /signup', over <= 0, `overflow ${over}`)
  check('both password boxes ask for a new password',
    (await page.locator('input[autocomplete="new-password"]').count()) === 2)
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/signup-380.png`, fullPage: true })

  const fill = async (password, again = password, email = VENDOR_EMAIL) => {
    await page.getByLabel('Your name').fill('Nina Vendor')
    await page.getByLabel('Company name').fill('Nina Supplies Pvt Ltd')
    await page.getByLabel(L('Email')).fill(email)
    await page.getByLabel(L('Password')).fill(password)
    await page.getByLabel('Repeat password').fill(again)
    await page.getByRole('button', { name: 'Create account' }).click()
  }
  await fill('a-long-enough-password', 'a-different-password')
  await page.getByText('The two passwords do not match').waitFor()
  check('repeat mismatch is caught in the browser', true)
  check('focus moves to the error', await page.evaluate(() => document.activeElement?.closest('[aria-live]') !== null
    && /do not match/.test(document.activeElement.textContent)))
  await fill('short')
  await page.getByText(/at least 12 characters/i).nth(1).waitFor()
  check('a short password shows the server message in the live region',
    /12 characters/.test(await page.locator('[aria-live]').first().innerText()))
  await fill('a-long-enough-password')
  await page.waitForURL(`${BASE}/portal`)
  await page.getByRole('heading', { name: /Your next.*chapter starts here/i }).waitFor()
  check('sign-up lands on /portal', true)
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/portal-380.png`, fullPage: true })

  // vendor navigation: only Your company and Account, on top and on the phone bar
  const links = await page.locator('nav a').evaluateAll((els) => els.filter((e) => !e.closest('footer')).map((e) => e.textContent.trim()))
  check('vendor nav is only Your company and Account', links.length > 0 && links.every((t) => t === 'Your company' || t === 'Account'), JSON.stringify(links))
  check('vendor has no Dashboard link', (await page.getByRole('link', { name: 'Dashboard' }).count()) === 0)
  for (const staffPath of ['/', '/new', '/models', '/users', '/runs/R-1']) {
    await page.goto(`${BASE}${staffPath}`)
    await page.waitForURL(`${BASE}/portal`)
  }
  check('a vendor opening a staff page lands on /portal', true)
  await page.goto(`${BASE}/signup`)
  await page.waitForURL(`${BASE}/portal`)
  check('a signed-in vendor opening /signup lands on /portal', true)
  await page.goto(`${BASE}/account`)
  await page.getByRole('heading', { name: 'Your account' }).waitFor()
  check('a vendor can open /account', true)

  // the duplicate, from a signed-out browser
  const dup = await newPage({ width: 380, height: 900 })
  dup.allow(409, /^\/api\/auth\/signup$/)
  await dup.page.goto(`${BASE}/signup`)
  await dup.page.getByLabel('Your name').fill('Nina Again')
  await dup.page.getByLabel('Company name').fill('Nina Supplies Pvt Ltd')
  await dup.page.getByLabel(L('Email')).fill(VENDOR_EMAIL)
  await dup.page.getByLabel(L('Password')).fill('a-long-enough-password')
  await dup.page.getByLabel('Repeat password').fill('a-long-enough-password')
  await dup.page.getByRole('button', { name: 'Create account' }).click()
  await dup.page.getByText('An account with this email already exists. Sign in instead.').waitFor()
  check('a duplicate shows the 409 text', true)
  check('the sign-up button is back after an error', await dup.page.getByRole('button', { name: 'Create account' }).isEnabled())
  await dup.context.close()
  await context.close()
}

// vendor portal: the step-by-step form, the status page, the correction (the vendor from the sign-up block above)
const SAMPLES = path.join(here, '../../backend/samples')
const sampleSub = (name) => JSON.parse(fs.readFileSync(path.join(SAMPLES, name, 'submission.json'), 'utf8'))
const overflow = (page) => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
const LONG_HINT = 'This tax ID does not look right. Check that the GSTIN has 15 characters, that it starts with your ' +
  'state code, and that the PAN inside it matches the PAN you typed above. Then try again.'
// Scroll each element in turn just into view at the bottom edge it can reach (or the page end), and check that
// Pip (the pet, its bubble and the tab bar it sits on) covers none of it. `which`: 'all' elements or the 'first'.
async function clearOfPip(page, selectors, which = 'all') {
  return page.evaluate(({ selectors, which }) => {
    const hit = (a, b) => !(a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top)
    const covered = []
    let els = selectors.flatMap((s) => [...document.querySelectorAll(s)]).filter((e) => e.offsetParent)
    if (which === 'first') els = els.slice(0, 1)
    for (const el of els) {
      // the lowest a vendor can scroll it: its bottom at the top of Pip, or as far as the page goes
      el.scrollIntoView({ block: 'end' })
      const pip = document.querySelector('.pet').getBoundingClientRect()
      const box = el.getBoundingClientRect()
      const room = pip.top - box.bottom
      if (room < 0) window.scrollBy(0, -room + 4)
      const now = el.getBoundingClientRect()
      const parts = [...document.querySelectorAll('.pet-speech, .pet-button, .pet-chat')].map((p) => p.getBoundingClientRect())
      if (parts.some((p) => hit(p, now))) covered.push(`${el.tagName}.${el.className}@${Math.round(now.top)}-${Math.round(now.bottom)} pip ${Math.round(pip.top)}`)
    }
    return { ok: els.length > 0 && covered.length === 0, detail: els.length ? covered.join('; ') : 'nothing found' }
  }, { selectors, which })
}
{
  const { context, page, allow } = await newPage()
  allow(404, /^\/api\/portal\/(track|runs)\/[^/]+$/)  // an unknown submission
  // A quick replace can meet the server still ending the old check for a moment; the page retries (I4).
  allow(429, /^\/api\/portal\/documents\/check$/)
  await page.goto(`${BASE}/login`)
  await page.getByLabel('Email').fill(VENDOR_EMAIL)
  await page.getByLabel('Password').fill('a-long-enough-password')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.waitForURL(`${BASE}/portal`)

  // empty state, then the form
  await page.getByText("You haven't added your company yet").waitFor()
  check('portal empty state invites the vendor', (await page.getByRole('link', { name: 'Add your company' }).count()) === 1)
  await page.waitForTimeout(500)
  check('no Change bank details link before a record is approved', (await page.getByRole('link', { name: 'Change bank details' }).count()) === 0)
  await page.setViewportSize({ width: 380, height: 900 })
  check('no horizontal scroll at 380px on /portal', (await overflow(page)) <= 0)
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/portal-home-380.png`, fullPage: true })
  await page.setViewportSize({ width: 1100, height: 900 })

  const fillStep = async (sub, step) => {
    const f = (label, value) => value == null ? null : page.getByLabel(L(label)).fill(String(value))
    if (step === 'company') {
      await page.getByLabel('Country of registration').selectOption(sub.company.country)
      await f('Legal company name', sub.company.legal_name)
      await f('Trade name (if different)', sub.company.trade_name)
      await page.getByLabel('Type of business').selectOption(sub.company.entity_type)
      await f('Registered address', sub.company.address.line1)
      await f('City', sub.company.address.city)
      await f('State / region', sub.company.address.state)
      await f('Postal code', sub.company.address.postal_code)
    } else if (step === 'tax') {
      await page.getByLabel(L('GSTIN')).fill(sub.tax.tax_id)
      if (sub.tax.pan) await f('PAN', sub.tax.pan)
    } else if (step === 'bank') {
      await f('Account holder name', sub.bank.account_holder)
      await f('Bank name', sub.bank.bank_name)
      await f('Account number', sub.bank.account_number)
      await f('IFSC code', sub.bank.ifsc)
    } else if (step === 'contact') {
      await f('Contact person', sub.contact.name)
      await f('Contact email', sub.contact.email)
      await f('Contact phone', sub.contact.phone)
      await page.getByLabel('What will you supply?').selectOption(sub.category)
      await f('Expected spend per year (USD)', sub.annual_spend_usd)
    }
  }
  // The document boxes carry the country's own names (ADR-0011); the samples below are Indian.
  const DOC_NAMES = docLabels('IN')
  const attach = async (sample, docs) => {
    for (const [type, file] of Object.entries(docs)) {
      await page.getByLabel(L(DOC_NAMES[type])).setInputFiles(path.join(SAMPLES, sample, file))
    }
  }
  const progress = () => page.locator('[aria-current="step"]').first().innerText()

  await page.getByRole('link', { name: 'Add your company' }).click()
  await page.waitForURL(`${BASE}/portal/new`)
  check('step 1 says Step 1 of 6: Company', (await progress()) === 'Step 1 of 6: Company', await progress())

  // Next only checks that required fields are filled; the error sits by the field and focus goes to it
  await page.getByLabel('Legal company name').fill('')
  await page.getByRole('button', { name: 'Next' }).click()
  await page.getByText('Required').first().waitFor()
  check('an empty required field says Required', (await page.getByText('Required').count()) >= 4)
  check('focus moves to the first empty field, the country', await page.evaluate(() => document.activeElement?.id === 'f-country'))
  {
    const select = page.getByLabel('Country of registration')
    check('the country is the first field and has a star', (await page.locator('.step-fields select, .step-fields input').first().getAttribute('id')) === 'f-country'
      && (await select.getAttribute('aria-required')) === 'true'
      && (await page.locator('label:has(#f-country) > span').first().innerText()).trim().endsWith('*'))
    check('the country offers India, the US, the UK and Germany',
      JSON.stringify(await select.locator('option').evaluateAll((os) => os.map((o) => o.value).filter(Boolean))) === JSON.stringify(['IN', 'US', 'GB', 'DE']))
    if (process.env.COUNTRY_SHOTS) {
      for (const [w, scheme] of [[380, 'light'], [380, 'dark'], [1280, 'light'], [1280, 'dark']]) {
        await page.setViewportSize({ width: w, height: 900 })
        await page.emulateMedia({ colorScheme: scheme })
        await page.screenshot({ path: `${process.env.COUNTRY_SHOTS}/country-step-${w}-${scheme}.png`, fullPage: true })
      }
      await page.emulateMedia({ colorScheme: 'light' })
      await page.setViewportSize({ width: 1100, height: 900 })
    }
  }

  // a draft: saved 2 s after typing stops, offered again after a reload, and never kept in the browser
  await page.getByLabel('Legal company name').fill('Draft Test Traders Ltd')
  await page.getByLabel('City').fill('Pune')
  await page.getByText(/^Saved at \d\d:\d\d$/).waitFor({ timeout: 8000 })
  check('typing shows "Saved at HH:MM" after a pause', true)
  check('a saved form does not ask before leaving', await page.evaluate(() => {
    const e = new Event('beforeunload', { cancelable: true }); window.dispatchEvent(e); return !e.defaultPrevented }))
  await page.getByLabel('City').fill('Pune East')
  await page.getByRole('link', { name: 'Account' }).first().click()
  await page.getByRole('heading', { name: 'Leave without sending?' }).waitFor()
  check('a change made since the last save still asks before leaving', true)
  const resaved = page.waitForResponse((r) => r.url().endsWith('/api/portal/draft') && r.request().method() === 'PUT')
  await page.getByRole('button', { name: 'Stay' }).click()
  await resaved
  await page.reload()
  await page.getByRole('button', { name: 'Continue where you left off' }).waitFor()
  check('a reload offers Continue where you left off and Start again', (await page.getByRole('button', { name: 'Start again' }).count()) === 1)
  await page.getByRole('button', { name: 'Continue where you left off' }).click()
  const got = [await page.getByLabel('Legal company name').inputValue(), await page.getByLabel('City').inputValue()]
  check('Continue brings the values back', got[0] === 'Draft Test Traders Ltd' && got[1] === 'Pune East', JSON.stringify(got))
  check('drafts keep nothing in browser storage', await page.evaluate(() => localStorage.length + sessionStorage.length) === 0)
  await page.getByRole('button', { name: 'Save and finish later' }).click()
  await page.waitForURL(`${BASE}/portal`)
  check('Save and finish later goes to the list without asking', true)
  await page.goto(`${BASE}/portal/new`)
  const draftCalls = []
  const noteDraft = (r) => { if (new URL(r.url()).pathname === '/api/portal/draft' && r.method() !== 'GET') draftCalls.push(r.method()) }
  page.on('request', noteDraft)
  await page.getByRole('button', { name: 'Start again' }).click()
  check('Start again leaves the form empty', (await page.getByLabel('City').inputValue()) === '')
  await page.waitForFunction(() => document.activeElement?.id === 'step-title', null, { timeout: 2000 }).catch(() => null)
  check('Start again puts focus on the step heading', await page.evaluate(() => document.activeElement?.id === 'step-title'))
  // Typing straight after the click is kept (the form is ready at once), and its save follows the delete.
  await page.getByLabel('City').fill('Pune')
  check('typing straight after Start again is kept', (await page.getByLabel('City').inputValue()) === 'Pune')
  await page.setViewportSize({ width: 380, height: 900 })
  await page.getByText(/^Saved at \d\d:\d\d$/).waitFor({ timeout: 8000 })
  page.off('request', noteDraft)
  check('the old draft is deleted before the new one is saved', draftCalls[0] === 'DELETE' && draftCalls.includes('PUT'), JSON.stringify(draftCalls))
  check('no horizontal scroll at 380px with the draft bar', (await overflow(page)) <= 0, String(await overflow(page)))
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/draft-bar-380.png` })
  await page.reload()
  await page.getByRole('button', { name: 'Continue where you left off' }).waitFor()
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/draft-banner-380.png` })
  await page.getByRole('button', { name: 'Start again' }).click()
  await page.setViewportSize({ width: 1100, height: 900 })
  await page.waitForFunction(() => fetch('/api/portal/draft').then(async (r) => r.status === 200 && (await r.json()).data === null), null, { timeout: 5000 })
  check('and Start again removes the draft', true)
  await page.getByLabel('Legal company name').fill('')

  const happy = sampleSub('01_happy_india')
  await fillStep(happy, 'company')
  await page.getByRole('button', { name: 'Next' }).click()
  check('step 2 says Step 2 of 6: Tax', (await progress()) === 'Step 2 of 6: Tax', await progress())
  check('the step heading has focus after Next', await page.evaluate(() => document.activeElement?.tagName === 'H2'))
  // ---- the country decides the rest (ADR-0011): a US company gets an EIN, a routing number and US documents;
  // changing the country clears what differs by country, with a notice.
  {
    const back = () => page.getByRole('button', { name: 'Back' }).click()
    const next = () => page.getByRole('button', { name: 'Next' }).click()
    await page.getByLabel(L('GSTIN')).fill(happy.tax.tax_id)
    await back()
    await page.getByLabel('Country of registration').selectOption('US')
    const note = page.locator('.country-note')
    await note.waitFor({ timeout: 3000 })
    check('changing the country says what was cleared', /changed the country to the United States, so we cleared: GSTIN\. /.test(await note.innerText()), await note.innerText())
    await next()
    check('a US company is asked for an EIN, not a GSTIN or PAN', (await page.getByLabel(L('EIN')).count()) === 1
      && (await page.getByLabel(L('EIN')).inputValue()) === '' && (await page.getByLabel(L('PAN')).count()) === 0
      && (await page.getByLabel(L('GSTIN')).count()) === 0)
    await page.getByLabel(L('EIN')).fill('12-3456789')
    await next()
    check('a US bank step has a routing number and no IFSC', (await page.getByLabel(L('ABA routing number')).count()) === 1
      && (await page.getByLabel(L('IFSC code')).count()) === 0)
    await page.getByLabel(L('Account holder name')).fill(happy.company.legal_name)
    await page.getByLabel(L('Account number')).fill('4471902266')
    await page.getByLabel(L('ABA routing number')).fill('071000014')
    await next()
    check('a routing number typo gets a hint', /typing mistake/.test(await page.locator('#f-routing_number-error').innerText().catch(() => '')))
    await page.getByLabel(L('ABA routing number')).fill('071000013')
    await next()
    await fillStep(happy, 'contact')
    await next()
    check('the US documents step uses US names', (await page.getByLabel(L('Form W-9 or IRS EIN letter')).count()) === 1
      && (await page.getByLabel(L('Bank letter or voided check')).count()) === 1
      && (await page.getByLabel(L('GST registration certificate')).count()) === 0)
    check('the US documents step says the country', (await page.getByText(/registered in the United States\./).count()) === 1)
    for (const [w, scheme] of [[380, 'light'], [380, 'dark'], [1280, 'light'], [1280, 'dark']]) {
      await page.setViewportSize({ width: w, height: 900 })
      await page.emulateMedia({ colorScheme: scheme })
      if (w === 380) check(`no horizontal scroll at 380px on the US documents step (${scheme})`, (await overflow(page)) <= 0, String(await overflow(page)))
      if (process.env.COUNTRY_SHOTS) await page.screenshot({ path: `${process.env.COUNTRY_SHOTS}/documents-us-${w}-${scheme}.png`, fullPage: true })
    }
    await page.emulateMedia({ colorScheme: 'light' })
    await page.setViewportSize({ width: 1100, height: 900 })
    // back to India: the US numbers go, the shared details stay
    for (let i = 0; i < 4; i++) await back()
    check('back on the company step', (await progress()) === 'Step 1 of 6: Company', await progress())
    await page.getByLabel('Country of registration').selectOption('IN')
    await note.waitFor({ timeout: 3000 })
    check('switching back clears the US tax and bank numbers', /changed the country to India, so we cleared: EIN, account number, ABA routing number\. /.test(await note.innerText()), await note.innerText())
    if (process.env.COUNTRY_SHOTS) {
      for (const w of [380, 1280]) {
        await page.setViewportSize({ width: w, height: 900 })
        await page.screenshot({ path: `${process.env.COUNTRY_SHOTS}/country-changed-${w}-light.png`, fullPage: true })
      }
      await page.setViewportSize({ width: 1100, height: 900 })
    }
    check('the shared details stay', (await page.getByLabel(L('Legal company name')).inputValue()) === happy.company.legal_name)
    await next()
    check('the GSTIN box is empty again', (await page.getByLabel(L('GSTIN')).inputValue()) === '')
  }
  // Pip: says the step intro, turns worried at a wrong tax ID, happy once it is fixed. It only guides.
  const pip = page.locator('.pet')
  const bubble = page.locator('.pet-bubble')
  check('Pip says the Tax step intro', /GSTIN/.test(await bubble.innerText()), await bubble.innerText())
  check('the bubble is a polite live region', (await bubble.getAttribute('aria-live')) === 'polite')
  const taxLabel = page.getByLabel(L('GSTIN'))
  const goodGstin = happy.tax.tax_id
  const badGstin = goodGstin.slice(0, -1) + (goodGstin.endsWith('A') ? 'B' : 'A')
  await page.getByLabel(L('PAN')).fill(happy.tax.pan)
  await taxLabel.fill(badGstin)
  // Typing a wrong GSTIN gets a calm hint that names the tax ID; Pip only turns worried once Next finds the problem.
  await page.waitForFunction(() => /tax id|gstin/i.test(document.querySelector('.pet-bubble')?.textContent || ''), null, { timeout: 5000 })
  check('the bubble names the tax ID', /tax id|gstin/i.test(await bubble.innerText()), await bubble.innerText())
  check('typing a wrong GSTIN does not make Pip worried yet',
    (await page.locator('.pet').getAttribute('data-mood')) !== 'worried')
  await page.getByRole('button', { name: 'Next' }).click()
  await page.waitForFunction(() => document.querySelector('.pet')?.dataset.mood === 'worried', null, { timeout: 5000 })
  check('Pip turns worried after Next finds a wrong GSTIN check character', true)
  await taxLabel.fill(goodGstin)
  await page.waitForFunction(() => document.querySelector('.pet-bubble')?.textContent.includes('Looks good.'), null, { timeout: 5000 })
  check('fixing it makes Pip say Looks good.', true)

  // reduced motion stops every Pip animation
  await page.emulateMedia({ reducedMotion: 'reduce' })
  check('reduced motion: Pip has no running animations',
    (await page.evaluate(() => document.querySelector('.pet').getAnimations({ subtree: true }).length)) === 0)
  await page.emulateMedia({ reducedMotion: 'no-preference' })

  // at 380px Pip does not cover the Back or Next buttons or the tab bar
  await page.setViewportSize({ width: 380, height: 800 })
  const nextBtn = page.getByRole('button', { name: 'Next' })
  const backBtn = page.getByRole('button', { name: 'Back' })
  const apart = (a, b) => a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y
  const pipBox = await pip.boundingBox()
  const nextBox = await nextBtn.boundingBox()
  const backBox = await backBtn.boundingBox()
  const tabsBox = await page.locator('.nav-tabs').boundingBox()
  const where = JSON.stringify({ pipBox, nextBox, backBox, tabsBox })
  check('at 380px Pip does not cover Next', apart(pipBox, nextBox), where)
  check('at 380px Pip does not cover Back', apart(pipBox, backBox), where)
  check('at 380px Pip does not cover the tab bar', !tabsBox || apart(pipBox, tabsBox), where)
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/pip-tax-380.png` })

  // a long worried hint (4 lines at 380px): scrolled to the bottom, Pip still covers none of the step's fields or buttons
  await page.route('**/api/pet/hint', (route) => route.fulfill({ contentType: 'application/json', body: JSON.stringify({
    mood: 'worried', hints: [{ field: 'tax', source: 'rule', text: LONG_HINT }] }) }))
  await taxLabel.fill(badGstin)
  // On a phone there is no bubble over the form: the hint is read out (live region) and Pip shows a dot.
  await page.waitForFunction((t) => document.querySelector('.pet [aria-live]')?.textContent === t, LONG_HINT, { timeout: 5000 })
  await page.unroute('**/api/pet/hint')
  check('at 380px Pip draws no bubble over the form', (await page.locator('.pet-speech').count()) === 0)
  check('at 380px a new hint puts a dot on Pip', (await page.locator('.pet-button.has-news').count()) === 1)
  const taxClear = await clearOfPip(page, ['.step-card input', '.step-card .error', '.step-card .hint', '.step-actions button'])
  check('at 380px Pip covers nothing on the Tax step once scrolled down', taxClear.ok, taxClear.detail)
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/pip-long-hint-380.png` })
  await page.evaluate(() => window.scrollTo(0, 0))
  await page.setViewportSize({ width: 1100, height: 900 })

  await fillStep(happy, 'tax')
  await page.getByRole('button', { name: 'Next' }).click()
  await page.getByRole('button', { name: 'Back' }).click()
  check('Back keeps what was typed', (await page.getByLabel(L('GSTIN')).inputValue()) === happy.tax.tax_id)
  await page.getByRole('button', { name: 'Next' }).click()
  await fillStep(happy, 'bank')
  // IFSC auto-fill (ADR-0010): the bank and branch come from the code; unknown or not found lets them type it
  {
    const status = page.locator('#ifsc-status')
    await status.filter({ hasText: 'Bank found: Saffron Harbour Bank' }).waitFor({ timeout: 5000 })
    const auto = page.getByLabel('Bank name (from the IFSC code)')
    check('the bank name is filled from the IFSC, read-only', (await auto.inputValue()) === happy.bank.bank_name
      && (await auto.getAttribute('readonly')) !== null)
    check('the IFSC box points at the live line', ((await page.getByLabel(L('IFSC code')).getAttribute('aria-describedby')) || '').includes('ifsc-status')
      && (await status.getAttribute('aria-live')) === 'polite')
    check('the bank name has no star', (await page.getByLabel('Bank name (from the IFSC code)').getAttribute('aria-required')) === null)
    for (const [w, scheme] of [[380, 'light'], [380, 'dark'], [1280, 'light'], [1280, 'dark']]) {
      await page.setViewportSize({ width: w, height: 900 })
      await page.emulateMedia({ colorScheme: scheme })
      if (w === 380) check(`no horizontal scroll at 380px on the bank step (${scheme})`, (await overflow(page)) <= 0, String(await overflow(page)))
      if (process.env.STEP2_SHOTS) await page.screenshot({ path: `${process.env.STEP2_SHOTS}/bank-step-found-${w}-${scheme}.png`, fullPage: true })
    }
    await page.emulateMedia({ colorScheme: 'light' })
    await page.setViewportSize({ width: 1100, height: 900 })
    await page.getByLabel(L('IFSC code')).fill('DOWN0000001')
    await status.filter({ hasText: "couldn't check this IFSC code just now" }).waitFor({ timeout: 5000 })
    const typed = page.getByLabel(L('Bank name'))
    check('an unknown lookup brings back the bank name box, emptied', (await typed.count()) === 1 && (await typed.inputValue()) === '')
    await typed.fill('Saffron Harbour Bank Ltd')
    for (const w of [380, 1280]) {
      await page.setViewportSize({ width: w, height: 900 })
      if (process.env.STEP2_SHOTS) await page.screenshot({ path: `${process.env.STEP2_SHOTS}/bank-step-unknown-${w}-light.png`, fullPage: true })
    }
    await page.setViewportSize({ width: 1100, height: 900 })
    await page.getByLabel(L('IFSC code')).fill('SFHB0001000')
    await status.filter({ hasText: "We couldn't find this IFSC code. Check it and try again." }).waitFor({ timeout: 5000 })
    check('a typed bank name is kept when the code is not found', (await typed.inputValue()) === 'Saffron Harbour Bank Ltd')
    await page.getByLabel(L('IFSC code')).fill(happy.bank.ifsc)
    await status.filter({ hasText: 'Bank found' }).waitFor({ timeout: 5000 })
  }
  await page.getByRole('button', { name: 'Next' }).click()
  await fillStep(happy, 'contact')
  await page.getByRole('button', { name: 'Next' }).click()
  check('step 5 says Step 5 of 6: Documents', (await progress()) === 'Step 5 of 6: Documents', await progress())
  // ask Pip a question: with VO_LLM=off the answer is the best help passage, with its page title as a chip
  await page.locator('.pet-button').click()
  const ask = page.getByLabel('Ask Pip a question')
  await ask.fill('which documents do I need in India?')
  await ask.press('Enter')
  await page.locator('.pet-chat .pet-source').first().waitFor({ timeout: 10000 })
  check('Pip answers with a source chip showing the help page title (the section heading in backend/help/documents.md)',
    (await page.locator('.pet-chat .pet-source').first().innerText()) === 'Which documents do I need in India?', await page.locator('.pet-chat').innerText())
  check('the answer is plain text', (await page.locator('.pet-chat .pet-answer').first().innerText()).length > 20)
  check('an answer from the help pages has no contact line', (await page.locator('.pet-chat .pet-contact').count()) === 0)
  await ask.fill('tell me a joke')
  await ask.press('Enter')
  await page.locator('.pet-chat .pet-contact a[href="mailto:procurement@example.test"]').waitFor({ timeout: 10000 })
  check('a refusal shows the procurement contact on its own line', (await page.locator('.pet-chat .pet-answer').nth(1).innerText()).startsWith('I can only help you fill in your own details.'))
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/pip-chat-1100.png` })
  await page.keyboard.press('Escape')
  check('Escape closes the chat and returns focus to Pip', await page.evaluate(() => !document.querySelector('.pet-chat') && document.activeElement?.classList.contains('pet-button')))
  await page.getByRole('button', { name: 'Minimise Pip' }).click()
  check('minimising stores one flag and nothing else', await page.evaluate(() => localStorage.length === 1 && localStorage.getItem('pip-minimised') === '1'))
  check('after minimising, focus is on the Show Pip button', await page.evaluate(() => document.activeElement?.getAttribute('aria-label') === 'Show Pip'))
  await page.getByRole('button', { name: 'Show Pip' }).click()
  check('after restoring, focus is on Pip again', await page.evaluate(() => document.activeElement?.getAttribute('aria-label') === 'Ask Pip, your helper'))
  await page.evaluate(() => localStorage.clear())
  check('logistics suppliers are told why insurance is needed', (await page.getByText(/work on our sites or carry our goods/).count()) === 1)

  // the browser checks the file type before sending
  fs.writeFileSync(path.join(VAR, 'not-a-pdf.txt'), 'hello')
  await page.getByLabel(L(DOC_NAMES.tax_certificate)).setInputFiles(path.join(VAR, 'not-a-pdf.txt'))
  await page.getByText(/is not a PDF/).waitFor()
  check('a non-PDF is refused in the browser', true)
  await page.getByRole('button', { name: 'Next' }).click()
  check('missing documents stop Next', (await progress()) === 'Step 5 of 6: Documents')
  check("the Documents step says files aren't saved in drafts", (await page.getByText("Files aren't saved in drafts. Attach them again before you send.").count()) === 1)
  // ---- the live document check (ADR-0008): advisory, never blocks, replace or send for review
  {
    // I4: a check that hangs gives up after 30 s, and the files queued behind it still get checked. A replaced
    // file stops its own check. M4: Check and send says which files are still being checked.
    let held = 0
    const stuck = []  // routes held with no answer; aborted (never sent on) before the route is removed
    await page.route('**/api/portal/documents/check', async (route) => {
      if (held++ === 0) { stuck.push(route); return }  // this check never gets an answer
      await route.continue()
    })
    const aborted = []
    const noteAbort = (r) => { if (new URL(r.url()).pathname === '/api/portal/documents/check') aborted.push(r.failure()?.errorText || 'failed') }
    page.on('requestfailed', noteAbort)
    const taxInput = page.getByLabel(L(DOC_NAMES.tax_certificate))
    await taxInput.setInputFiles(path.join(SAMPLES, '01_happy_india', 'gst_certificate.pdf'))
    await page.locator('#f-tax_certificate-check').getByText('Checking your document...').waitFor()
    await page.getByLabel(L(DOC_NAMES.incorporation_certificate)).setInputFiles(path.join(SAMPLES, '01_happy_india', 'certificate_of_incorporation.pdf'))
    for (const [type, file] of Object.entries(happy.documents)) {
      if (type === 'insurance_certificate') await page.getByLabel(L(DOC_NAMES[type])).setInputFiles(path.join(SAMPLES, '01_happy_india', file))
    }
    await page.getByLabel(L(DOC_NAMES.bank_letter)).setInputFiles(path.join(SAMPLES, '01_happy_india', happy.documents.bank_letter))
    await page.getByRole('button', { name: 'Next' }).click()
    const waiting = await page.locator('.review-group.attention').innerText()
    check('Check and send says which files are still being checked', /Still being checked/.test(waiting), waiting)
    await page.locator('.review-group.attention').getByRole('button', { name: 'Edit documents' }).click()
    await page.locator('#f-tax_certificate-check').getByText("We couldn't check this file right now", { exact: false }).waitFor({ timeout: 40000 })
    check('a hung check gives up with a quiet note', true)
    await page.locator('#f-incorporation_certificate-check.doc-check-ok').waitFor({ timeout: 30000 })
    check('the files queued behind a hung check still get checked', true)
    // Replacing a file whose check is still running stops that request.
    await page.locator('#f-bank_letter-check.doc-check-ok').waitFor({ timeout: 30000 })  // the queue is empty again
    await page.locator('#f-insurance_certificate-check.doc-check-ok').waitFor({ timeout: 30000 })
    held = 0
    await taxInput.setInputFiles(path.join(SAMPLES, '07_edge_wrong_document', 'gst_certificate.pdf'))
    await page.locator('#f-tax_certificate-check').getByText('Checking your document...').waitFor()
    await page.waitForTimeout(300)
    await taxInput.setInputFiles(path.join(SAMPLES, '01_happy_india', 'gst_certificate.pdf'))
    await page.locator('#f-tax_certificate-check.doc-check-ok').waitFor({ timeout: 30000 })
    check('replacing a file aborts its running check', aborted.length >= 1, JSON.stringify(aborted))
    page.off('requestfailed', noteAbort)
    for (const route of stuck) await route.abort().catch(() => null)
    await page.unroute('**/api/portal/documents/check')
    const removes = page.locator('.field-chosen').getByRole('button', { name: 'Remove' })
    while (await removes.count()) await removes.first().click()
  }
  {
    const bankInput = page.getByLabel(L(DOC_NAMES.bank_letter))
    const box = page.locator('#f-bank_letter-check')
    await bankInput.setInputFiles(path.join(SAMPLES, '09_edge_blurry_photo', 'cheque_photo.pdf'))
    await box.getByText("We couldn't read this file.").waitFor({ timeout: 30000 })
    check('a blurry photo gets "couldn\'t read" with a plain reason', (await box.innerText()).includes('blurry, too dark or faded'), await box.innerText())
    check('the result is tied to the file input', ((await bankInput.getAttribute('aria-describedby')) || '').includes('f-bank_letter-check'))
    check('the result is announced in the live region', /Bank letter or cancelled cheque: We couldn't read this file/.test(await page.locator('[aria-live="polite"].sr-only').innerText()))
    check('no internal word reaches the vendor', !/fraud|sanction|registry|model|score|edit|forg|duplicate/i.test(await box.innerText()))
    // replace through the button: it opens the file picker
    const [chooser] = await Promise.all([page.waitForEvent('filechooser'), box.getByRole('button', { name: 'Upload a different file' }).click()])
    await chooser.setFiles(path.join(SAMPLES, '07_edge_wrong_document', 'bank_proof.pdf'))
    await box.getByText('This file may need a second look.').waitFor({ timeout: 30000 })
    check('replacing the file checks the new one (an invoice is not a bank letter)', /couldn't tell that this is a bank letter|looks like a .*but you attached it as the bank letter/.test(await box.innerText()), await box.innerText())
    await box.getByRole('button', { name: 'This is correct, send it for review' }).click()
    await box.getByText('A person will check this document').waitFor()
    check('send for review shows a chip and moves focus to Undo', await page.evaluate(() => /^Undo/.test(document.activeElement?.textContent || '')))
    await box.getByRole('button', { name: /Undo/ }).click()
    check('Undo removes the chip and focus returns', (await box.getByText('A person will check this document').count()) === 0
      && await page.evaluate(() => document.activeElement?.textContent === 'This is correct, send it for review'))
    await box.getByRole('button', { name: 'This is correct, send it for review' }).click()
    await box.getByLabel('Anything we should know? (optional)').fill('This is our bank proof.')
    for (const [type, file] of Object.entries(happy.documents)) {
      if (type !== 'bank_letter') await page.getByLabel(L(DOC_NAMES[type])).setInputFiles(path.join(SAMPLES, '01_happy_india', file))
    }
    await page.getByRole('button', { name: 'Next' }).click()
    check('a document that needs attention never blocks Next', (await progress()) === 'Step 6 of 6: Check and send', await progress())
    const attention = page.locator('.review-group.attention')
    check('Check and send lists it with the vendor\'s choice', (await attention.innerText()).includes('You asked a person to check it.'), await attention.innerText().catch(() => ''))
    await attention.getByRole('button', { name: 'Edit documents' }).click()
    check('nothing from the check is kept in browser storage', await page.evaluate(() => localStorage.length + sessionStorage.length) === 0)
  }
  await attach('01_happy_india', happy.documents)
  await page.locator('.doc-check-ok').nth(3).waitFor({ timeout: 30000 })
  check('every good file gets a quiet tick', (await page.locator('.doc-check-ok').count()) === 4)
  check('a replaced file drops its review request', (await page.getByText('A person will check this document').count()) === 0)
  await page.setViewportSize({ width: 380, height: 900 })
  check('no horizontal scroll at 380px with check results', (await overflow(page)) <= 0, String(await overflow(page)))
  await page.setViewportSize({ width: 1100, height: 900 })
  await page.getByRole('button', { name: 'Next' }).click()
  check('with every file fine there is no list to look at', (await page.locator('.review-group.attention').count()) === 0)
  check('step 6 says Step 6 of 6: Check and send', (await progress()) === 'Step 6 of 6: Check and send', await progress())

  const review = await page.locator('main').innerText()
  check('review lists the values', review.includes(happy.company.legal_name) && review.includes(happy.tax.tax_id), review.slice(0, 600))
  check('review masks the account number but for the last 4', !review.includes(happy.bank.account_number) && review.includes('3365'))
  check('every group has an Edit link', (await page.getByRole('button', { name: /^Edit/ }).count()) === 5)
  check('nothing is kept in browser storage', await page.evaluate(() => localStorage.length + sessionStorage.length) === 0)

  await page.setViewportSize({ width: 380, height: 900 })
  check('no horizontal scroll at 380px on /portal/new', (await overflow(page)) <= 0, String(await overflow(page)))
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/portal-new-380.png`, fullPage: true })
  await page.setViewportSize({ width: 1100, height: 900 })

  // Edit goes back to its step with the value still there
  await page.getByRole('button', { name: 'Edit tax details' }).click()
  check('Edit goes to that step', (await progress()) === 'Step 2 of 6: Tax')
  check('Edit keeps the value', (await page.getByLabel(L('GSTIN')).inputValue()) === happy.tax.tax_id)
  for (let i = 0; i < 4; i++) await page.getByRole('button', { name: 'Next' }).click()
  check('Next from Edit comes back to Check and send', (await progress()) === 'Step 6 of 6: Check and send', await progress())

  // leaving with unsent values asks first
  await page.getByRole('link', { name: 'Account' }).first().click()
  await page.getByRole('heading', { name: 'Leave without sending?' }).waitFor()
  check('leaving with unsent values asks first', true)
  await page.getByRole('button', { name: 'Stay' }).click()
  check('Stay keeps the form', (await progress()) === 'Step 6 of 6: Check and send')

  await page.getByRole('button', { name: 'Send for checking' }).click()
  await page.waitForURL(/\/portal\/track\/[^/]+$/)
  const happyUrl = page.url()
  check('Send goes to the status page', true)
  await page.locator('.chip').first().waitFor()
  await page.locator('.status-panel .chip', { hasText: 'Accepted' }).waitFor({ timeout: 60000 })
  check('the happy submission ends as Approved', true)
  check('the status page shows a plain line', (await page.getByText(/You are approved/).count()) === 1, String(await page.getByText(/You are approved/).count()))
  check('the status page shows the messages', (await page.getByRole('heading', { name: 'Messages' }).count()) === 1)
  await page.setViewportSize({ width: 380, height: 900 })
  check('no horizontal scroll at 380px on /portal/runs/:id', (await overflow(page)) <= 0, String(await overflow(page)))
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/portal-run-380.png`, fullPage: true })
  await page.setViewportSize({ width: 1100, height: 900 })

  // the list shows it
  await page.goto(`${BASE}/portal`)
  await page.getByRole('link', { name: happy.company.legal_name }).waitFor()
  check('the list shows the submission with its status', (await page.locator('.sub-row .chip', { hasText: 'Approved' }).count()) === 1)
  await page.goto(`${BASE}/portal/runs/R-does-not-exist`)
  await page.getByText("We couldn't find that submission.").waitFor()
  check('an unknown submission says so, with a way back', (await page.getByRole('link', { name: 'Back to your submissions' }).count()) === 1)

  // ---- bank-detail change: the vendor asks, two different staff members approve
  {
    const NEW_BANK = { account_holder: 'Brightline Logistics Private Limited', bank_name: 'Saffron Harbour Bank',
      account_number: '50200099887766', ifsc: 'SFHB0000456' }
    const OLD_ACCOUNT = happy.bank.account_number
    const letterPdf = path.join(VAR, 'new-bank-letter.pdf')
    execFileSync(PY, ['-c',
      `import sys; from scripts.make_samples import cheque_letter; ` +
      `open(sys.argv[1],'wb').write(cheque_letter('Saffron Harbour Bank','BRIGHTLINE LOGISTICS PRIVATE LIMITED','50200099887766','SFHB0000456','2026-10-01','Thane West Branch'))`,
      letterPdf], { cwd: path.join(here, '../../backend') })
    const vendorSaw = []  // every bank-change answer the vendor's browser received
    page.on('response', async (r) => {
      if (/\/api\/portal\/bank-/.test(r.url())) vendorSaw.push(await r.text().catch(() => ''))
    })

    await page.goto(`${BASE}/portal`)
    await page.getByRole('link', { name: 'Change bank details' }).waitFor()
    check('an approved vendor sees Change bank details', true)
    await page.getByRole('link', { name: 'Change bank details' }).click()
    await page.waitForURL(`${BASE}/portal/bank-change`)
    await page.getByRole('heading', { name: 'Change your bank details' }).waitFor()
    for (const label of ['Account holder name', 'Bank name', 'Account number', 'IFSC code', 'Bank letter (PDF)']) {
      if ((await page.getByLabel(L(label)).count()) !== 1) check(`the bank change form has ${label}`, false)
    }
    check("an Indian vendor's form has only Indian bank fields (IFSC, no sort code or IBAN)",
      (await page.getByLabel(L('Sort code')).count()) === 0 && (await page.getByLabel(L('IBAN')).count()) === 0)
    await page.setViewportSize({ width: 380, height: 900 })
    check('no horizontal scroll at 380px on the bank change form', (await overflow(page)) <= 0, String(await overflow(page)))
    if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/bank-change-form-380.png`, fullPage: true })
    await page.setViewportSize({ width: 1100, height: 900 })
    // empty send: errors are announced and focus lands on the first
    await page.getByRole('button', { name: 'Send the request' }).click()
    await page.getByRole('alert').first().waitFor()
    check('an empty request shows an announced error', (await page.getByRole('alert').count()) >= 1)
    check('focus moves to the first empty field', await page.evaluate(() => document.activeElement?.id === 'f-account_holder'))
    await page.getByLabel(L('Account holder name')).fill(NEW_BANK.account_holder)
    await page.getByLabel(L('Bank name')).fill(NEW_BANK.bank_name)
    await page.getByLabel(L('Account number')).fill(NEW_BANK.account_number)
    await page.getByLabel(L('IFSC code')).fill(NEW_BANK.ifsc)
    await page.locator('#ifsc-status', { hasText: 'Bank found: Saffron Harbour Bank' }).waitFor({ timeout: 5000 })
    check('the bank change form fills the bank from the IFSC', (await page.getByLabel('Bank name (from the IFSC code)').inputValue()) === NEW_BANK.bank_name)
    await page.getByLabel(L('Bank letter (PDF)')).setInputFiles(letterPdf)
    await page.getByRole('button', { name: 'Send the request' }).click()
    await page.getByRole('heading', { name: 'Your request' }).waitFor()
    check('sending shows Your request with a plain status word', (await page.locator('.bank-request .chip', { hasText: /^(Received|Being checked)$/ }).count()) === 1)
    check('focus moves to the new request', await page.evaluate(() => /Your request/.test(document.activeElement?.textContent || '')))
    check('no second form while a request waits', (await page.getByRole('button', { name: 'Send the request' }).count()) === 0)
    await page.setViewportSize({ width: 380, height: 900 })
    check('no horizontal scroll at 380px on the request page', (await overflow(page)) <= 0, String(await overflow(page)))
    if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/bank-change-sent-380.png`, fullPage: true })
    await page.setViewportSize({ width: 1100, height: 900 })

    const staffCtx = []
    const staff = async (who, viewport) => {
      const s = await newPage(viewport)
      staffCtx.push(s.context)
      await s.page.goto(`${BASE}/login`)
      await signIn(s.page, who)
      await s.page.waitForURL(`${BASE}/`)
      await s.page.goto(`${BASE}/bank-changes`)
      await s.page.getByRole('heading', { name: 'Bank changes', level: 1 }).waitFor()
      await s.page.getByRole('link', { name: new RegExp(happy.company.legal_name, 'i') }).first().click()
      await s.page.getByRole('heading', { name: 'Change of bank details' }).waitFor()
      return s
    }

    // the viewer can look but not decide
    {
      const v = await staff('viewer')
      check('viewer sees the old and new bank, masked', (await v.page.getByText('•••• 3365').count()) >= 1 && (await v.page.getByText('•••• 7766').count()) >= 1)
      const text = await v.page.locator('main').innerText()
      check('staff pages never show a full account number', !text.includes(OLD_ACCOUNT) && !text.includes(NEW_BANK.account_number))
      for (const name of [/^Approve/, /^Confirm/, /^Reject/]) {
        if ((await v.page.getByRole('button', { name }).count()) !== 0) check(`a viewer has no ${name} button`, false)
      }
      check('a viewer has no Approve, Confirm or Reject buttons', true)
      check('a viewer has no bank letter link', (await v.page.getByRole('link', { name: /bank letter/i }).count()) === 0)
      check('a viewer has no decision checkbox', (await v.page.getByRole('checkbox').count()) === 0)
      await v.context.close()
    }

    // the reviewer approves (first approver)
    const r = await staff('reviewer')
    await r.page.setViewportSize({ width: 380, height: 900 })
    check('no horizontal scroll at 380px on the staff detail', (await overflow(r.page)) <= 0, String(await overflow(r.page)))
    if (process.env.SHOTS) await r.page.screenshot({ path: `${process.env.SHOTS}/bank-change-staff-380.png`, fullPage: true })
    await r.page.setViewportSize({ width: 1100, height: 900 })
    const called = 'I called the vendor on the phone number we already hold and they confirmed this change'
    check('the reviewer can open the bank letter', (await r.page.getByRole('link', { name: /bank letter/i }).count()) === 1)
    const approve = r.page.getByRole('button', { name: 'Approve', exact: true })
    check('Approve stays off until the call box is ticked', await approve.isDisabled())
    check('the call checkbox text is exact', (await r.page.getByLabel(called, { exact: true }).count()) === 1)
    check('the number on file is shown by the checkbox', (await r.page.locator('.on-file').getByText(happy.contact.phone).count()) === 1)
    check('with a link to the approved run', (await r.page.locator('.on-file').getByRole('link', { name: /approved run/ }).count()) === 1)
    const box = await r.page.getByLabel(called, { exact: true }).boundingBox()
    check('the call checkbox is at least 24px', box && box.width >= 24 && box.height >= 24, JSON.stringify(box))
    await r.page.getByLabel(called, { exact: true }).check()
    await r.page.getByLabel('Note for the record').fill('Phoned the number on file; they confirmed.')
    await approve.click()
    await r.page.getByText('Waiting for a second person').first().waitFor()
    check('after Approve it waits for a second person', true)
    check('focus moves to the status after Approve', await r.page.evaluate(() => /Waiting for a second person/.test(document.activeElement?.textContent || '')))
    const confirmOwn = r.page.getByRole('button', { name: 'Confirm', exact: true })
    check('the first approver sees Confirm disabled', await confirmOwn.isDisabled())
    check('with the reason', (await r.page.getByText('You approved this; another person must confirm').count()) === 1)
    await r.context.close()

    // the admin confirms (second person)
    const a = await staff('admin')
    await a.page.getByRole('button', { name: 'Confirm', exact: true }).click()
    await a.page.getByText('Applied', { exact: true }).first().waitFor()
    check('the admin confirms and the change is applied', true)
    check('the history lists the approval', (await a.page.getByText('First approval', { exact: true }).count()) >= 1)
    // the approved run's page now says the bank changed, with the masked bank in use and a link to the change
    const runLink = await a.page.evaluate(async () => {
      const list = await (await fetch('/api/vendors', { credentials: 'same-origin' })).json()
      return list.find((v) => v.bank_change_id)?.run_id
    })
    await a.page.goto(`${BASE}/runs/${runLink}`)
    const note = a.page.locator('.bank-changed')
    await note.waitFor()
    const noteText = await note.innerText()
    check('the run page notes the applied bank change', /Bank details changed on \d{4}-\d{2}-\d{2} — see BC-/.test(noteText) && noteText.includes('•••• 7766'), noteText)
    check('the note links to the bank change', (await note.getByRole('link', { name: /^BC-/ }).count()) === 1)
    await a.page.setViewportSize({ width: 380, height: 900 })
    check('no horizontal scroll at 380px on the run page with the note', (await overflow(a.page)) <= 0, String(await overflow(a.page)))
    await a.context.close()

    // the vendor sees Changed, and never a full account number
    await page.goto(`${BASE}/portal/bank-change`)
    await page.locator('.chip', { hasText: 'Changed' }).waitFor()
    check('the vendor sees Changed', true)
    const vendorText = await page.locator('main').innerText()
    check('the vendor never sees a full account number on the page',
      !vendorText.includes(NEW_BANK.account_number) && !vendorText.includes(OLD_ACCOUNT))
    check('nor in any bank-change answer', vendorSaw.length > 0 && vendorSaw.every((t) => !t.includes(NEW_BANK.account_number) && !t.includes(OLD_ACCOUNT)))
    await page.setViewportSize({ width: 380, height: 900 })
    check('no horizontal scroll at 380px after Changed', (await overflow(page)) <= 0, String(await overflow(page)))
    await page.setViewportSize({ width: 1100, height: 900 })
    for (const c of staffCtx) await c.close().catch(() => null)
    await page.goto(`${BASE}/portal`)
  }

  // a submission that needs a correction
  const edge = sampleSub('03_edge_personal_bank_account')
  await page.goto(`${BASE}/portal/new`)
  for (const step of ['company', 'tax', 'bank', 'contact']) {
    await fillStep(edge, step)
    await page.getByRole('button', { name: 'Next' }).click()
  }
  await attach('03_edge_personal_bank_account', edge.documents)
  await page.getByRole('button', { name: 'Next' }).click()
  await page.getByRole('button', { name: 'Send for checking' }).click()
  await page.waitForURL(/\/portal\/track\/[^/]+$/)
  const edgeUrl = page.url()
  await page.locator('.status-panel .chip', { hasText: 'On hold' }).waitFor({ timeout: 60000 })
  check('a problem submission ends as We need something from you', true)
  await page.getByRole('heading', { name: 'Send the correction' }).waitFor()
  check('the correction form shows', true)
  await page.setViewportSize({ width: 380, height: 900 })
  check('no horizontal scroll at 380px on the correction form', (await overflow(page)) <= 0, String(await overflow(page)))
  check('the status page shows the procurement contact', (await page.locator('.status-panel a[href="mailto:procurement@example.test"]').count()) === 1)
  // the same long text in Pip's bubble: scrolled down, it covers no part of the correction form.
  // Pip hides its bubble on the matchMedia change that the resize fires: give React that render (up to 2 s) first.
  await page.locator('.pet-speech').waitFor({ state: 'detached', timeout: 2000 }).catch(() => null)
  check('at 380px Pip draws no bubble on the status page', (await page.locator('.pet-speech').count()) === 0)
  const fixClear = await clearOfPip(page, ['.correction input', '.correction select', '.correction .step-actions button'])
  check('at 380px Pip covers nothing on the correction form once scrolled down', fixClear.ok, fixClear.detail)
  const msgClear = await clearOfPip(page, ['.message .msg-body'], 'first')
  check('at 380px Pip leaves the message text readable', msgClear.ok, msgClear.detail)
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/portal-correction-380.png`, fullPage: true })
  await page.setViewportSize({ width: 1100, height: 900 })
  await page.goto(`${BASE}/portal`)
  await page.locator('.sub-row.needs-you').waitFor()
  check('the list highlights it with a Send the correction button', (await page.locator('.sub-row.needs-you').getByRole('link', { name: 'Send the correction' }).count()) === 1)
  await page.goto(edgeUrl)
  const fix = JSON.parse(fs.readFileSync(path.join(SAMPLES, '03_edge_personal_bank_account', 'resubmission.json'), 'utf8'))
  await page.getByRole('heading', { name: 'Send the correction' }).waitFor()
  for (const label of ['Legal company name', 'Registered address', 'City', 'Type of business', 'What will you supply?', 'Expected spend per year (USD)']) {
    if ((await page.getByLabel(label).count()) !== 1) check(`the correction form has ${label}`, false)
  }
  check('the correction form can change company, address, type, category and spend', true)
  // walkthrough 13: the fields the ask is about are marked, read out and reachable from the list above the form
  const holder = page.getByLabel(L('Account holder name'))
  check('the asked field is marked invalid until it is filled', (await holder.getAttribute('aria-invalid')) === 'true')
  check('and its "We asked about this" line is read with it', await holder.evaluate((el) =>
    (el.getAttribute('aria-describedby') || '').split(' ').some((id) => document.getElementById(id)?.textContent === 'We asked about this.')))
  check('a field we did not ask about is not marked', (await page.getByLabel(L('City')).getAttribute('aria-invalid')) === null)
  await page.locator('.asked-summary').getByRole('button', { name: 'Account holder name' }).click()
  check('the list above the form moves focus to the field', await holder.evaluate((el) => el === document.activeElement))
  await page.getByLabel(L('IFSC code')).fill('ASCB1')
  await page.getByLabel(L('City')).focus()
  check('the correction form gives the same format hint as the first form', await page.getByText('It is 11 characters, like SFHB0001234.').count() > 0)
  check('the correction form has no foreign bank fields', (await page.getByLabel(L('Sort code')).count()) === 0
    && (await page.getByLabel(L('IBAN')).count()) === 0 && (await page.getByLabel('Country of registration').count()) === 0)
  await page.getByLabel(L('IFSC code')).fill('')
  await page.getByLabel(L(DOC_NAMES.bank_letter)).setInputFiles(path.join(VAR, 'not-a-pdf.txt'))
  await page.getByRole('button', { name: 'Send the correction' }).click()
  await page.getByText('One of the files cannot be sent').waitFor()
  check('a bad file on the correction shows a message', true)
  await page.waitForFunction(() => /cannot be sent/.test(document.activeElement?.textContent || ''), null, { timeout: 3000 }).catch(() => null)
  check('focus moves to that message', await page.evaluate(() => /cannot be sent/.test(document.activeElement?.textContent || '')))
  await page.getByLabel(L('Account holder name')).fill(fix.bank.account_holder)
  await page.getByLabel(L('Bank name')).fill(fix.bank.bank_name)
  await page.getByLabel(L('Account number')).fill(fix.bank.account_number)
  await page.getByLabel(L('IFSC code')).fill(fix.bank.ifsc)
  await page.getByLabel(L(DOC_NAMES.bank_letter)).setInputFiles(path.join(SAMPLES, '03_edge_personal_bank_account', fix.documents.bank_letter))
  await page.getByRole('button', { name: 'Send the correction' }).click()
  await page.waitForFunction((old) => location.href !== old && /\/portal\/track\//.test(location.href), edgeUrl)
  check('sending the correction opens the new submission', true)
  await page.locator('.status-panel .chip', { hasText: 'Accepted' }).waitFor({ timeout: 60000 })
  check('the corrected submission ends as Approved', true)

  // ---- send for review, end to end: the vendor's request reaches staff as a review row with the note
  {
    const wrong = sampleSub('07_edge_wrong_document')
    await page.goto(`${BASE}/portal/new`)
    for (const step of ['company', 'tax', 'bank', 'contact']) {
      await fillStep(wrong, step)
      await page.getByRole('button', { name: 'Next' }).click()
    }
    await attach('07_edge_wrong_document', wrong.documents)
    const box = page.locator('#f-bank_letter-check')
    await box.getByRole('button', { name: 'This is correct, send it for review' }).click({ timeout: 30000 })
    await box.getByLabel('Anything we should know? (optional)').fill('Our bank sent this as proof.')
    await page.getByRole('button', { name: 'Next' }).click()
    // Keep the `submission` field the page sends (Playwright does not expose a multipart body with files).
    await page.evaluate(() => {
      const send = window.fetch
      window.fetch = (url, options) => {
        if (String(url).endsWith('/api/portal/runs') && options?.body instanceof FormData) window.__sentSubmission = options.body.get('submission')
        return send(url, options)
      }
    })
    await page.getByRole('button', { name: 'Send for checking' }).click()
    await page.waitForFunction(() => typeof window.__sentSubmission === 'string')
    const body = JSON.parse(await page.evaluate(() => window.__sentSubmission))
    check('the send carries review_requested and the note, and no check result',
      JSON.stringify(body.document_reviews) === JSON.stringify({ bank_letter: { review_requested: true, note: 'Our bank sent this as proof.' } })
      && !/needs_attention|could_not_read|"status"/.test(JSON.stringify(body)), JSON.stringify(body.document_reviews))
    await page.waitForURL(/\/portal\/track\/[^/]+$/)
    const runId = page.url().split('/').pop()
    await page.locator('.status-panel .chip', { hasText: 'On hold' }).waitFor({ timeout: 60000 })
    check('the server still checks the file itself (the invoice is asked for again)', true)
    check('the vendor never sees the review row or the note on the status page', !(await page.locator('main').innerText()).includes('Our bank sent this'))
    const staff = await browser.newContext()
    const login = await staff.request.post(`${BASE}/api/auth/login`, { data: { email: 'reviewer@example.test', password: 'demo-password-reviewer' } })
    check('staff sign in to look', login.ok())
    const run = await (await staff.request.get(`${BASE}/api/runs/${runId}`)).json()
    const row = (run.result?.checks || []).find((c) => c.id === 'vendor_asked_review:bank_letter')
    check('staff see "vendor asked for a person to check", with the note kept apart from our words',
      row?.result === 'review' && row.evidence?.note === 'Our bank sent this as proof.' && !row.reason.includes('Our bank'), JSON.stringify(row))
    await staff.close()
  }

  // ---- expiry notice: VO_TODAY is a week before the corrected sample's insurance certificate runs out
  {
    await page.goto(`${BASE}/portal`)
    const note = page.locator('.expiry-notice')
    await note.first().waitFor()
    const text = await note.first().innerText()
    check('the vendor sees the insurance notice', text.includes('Your insurance certificate expires on 2027-03-31. Please email your new certificate to procurement@example.test.'), text)
    check('the insurance notice has no link into a new submission', (await note.first().getByRole('link').count()) === 0)
    check('no bank letter notice yet (the letter is recent)', (await note.count()) === 1)
    await page.setViewportSize({ width: 380, height: 900 })
    check('no horizontal scroll at 380px on the portal home with a notice', (await overflow(page)) <= 0, String(await overflow(page)))
    if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/portal-notice-380.png`, fullPage: true })
    await page.setViewportSize({ width: 1100, height: 900 })
  }
  await context.close()
}
{
  // sign-in sends a vendor to /portal; the demo vendor is listed
  const { context, page } = await newPage()
  await page.goto(`${BASE}/login?next=%2Fruns%2FR-1`)
  await page.getByRole('button', { name: 'Vendor' }).click()
  check('demo vendor fills the form', (await page.getByLabel('Email').inputValue()) === 'vendor@example.test')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.waitForURL(`${BASE}/portal`)
  check('a vendor signing in with a staff next lands on /portal', true)
  await context.close()
}
{
  const { context, page } = await newPage()
  await page.goto(`${BASE}/login?next=%2Fportal`)
  await signIn(page, 'vendor', 'demo-password-vendor')
  await page.waitForURL(`${BASE}/portal`)
  await page.getByRole('heading', { name: /Your next.*chapter starts here/i }).waitFor()
  check('a vendor signing in with next=/portal stays there', true)
  await context.close()
}
{
  // staff do not get the portal
  const { context, page } = await newPage()
  await page.goto(`${BASE}/login`)
  await signIn(page, 'reviewer')
  await page.waitForURL(`${BASE}/`)
  await page.goto(`${BASE}/signup`)
  await page.waitForURL(`${BASE}/`)
  check('a signed-in reviewer opening /signup lands on /', true)
  await page.goto(`${BASE}/portal`)
  await page.getByText("Your role can't open this page").waitFor()
  check('a reviewer on /portal sees the role panel', true)
  check('staff have no Your company link', (await page.getByRole('link', { name: 'Your company' }).count()) === 0)
  await context.close()
}
{
  // the Users page lists vendors as Vendor, with the company and a disabled role select
  const { context, page } = await newPage()
  await page.goto(`${BASE}/login`)
  await signIn(page, 'admin')
  await page.waitForURL(`${BASE}/`)
  await page.goto(`${BASE}/users`)
  const row = page.locator('tr', { hasText: VENDOR_EMAIL })
  await row.waitFor()
  check('Users shows the vendor as Vendor', /Vendor/.test(await row.locator('td').nth(1).innerText()))
  check('Users shows the company', (await row.innerText()).includes('Nina Supplies Pvt Ltd'))
  check('the vendor role select is disabled', await row.getByLabel(`Role for ${VENDOR_EMAIL}`).isDisabled())
  check('an admin can still set a vendor temporary password', (await row.getByRole('button', { name: 'Set temporary password' }).count()) === 1)
  check('an admin can still switch a vendor off', await row.getByLabel(`Active for ${VENDOR_EMAIL}`).isEnabled())

  // a temporary password sends the vendor to /account, like staff
  await row.getByRole('button', { name: 'Set temporary password' }).click()
  await row.getByLabel('New temporary password').fill('vendor-temporary-pass')
  await row.getByRole('button', { name: 'Save password' }).click()
  await row.getByText('Temporary password set').waitFor()
  const v = await newPage()
  await v.page.goto(`${BASE}/login`)
  await v.page.getByLabel('Email').fill(VENDOR_EMAIL)
  await v.page.getByLabel('Password').fill('vendor-temporary-pass')
  await v.page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await v.page.waitForURL(`${BASE}/account`)
  await v.page.getByText('Choose a new password before you go on').waitFor()
  check('a vendor with a temporary password lands on /account', true)
  await v.page.goto(`${BASE}/portal`)
  await v.page.waitForURL(`${BASE}/account`)
  check('and the portal sends them back to /account', true)
  await v.context.close()
  await context.close()
}

// users page: add a user, last-admin refusal, temporary password
{
  const { context, page, allow } = await newPage()
  allow(422, /^\/api\/users$/)           // the password rule
  allow(409, /^\/api\/users$/)           // the duplicate email
  allow(409, /^\/api\/users\/\d+$/)      // the last admin
  await page.goto(`${BASE}/login`)
  await signIn(page, 'admin')
  await page.waitForURL(`${BASE}/`)
  await page.goto(`${BASE}/users`)
  await page.getByRole('heading', { name: 'Users' }).waitFor()

  await page.getByLabel(L('Name')).fill('New Viewer')
  await page.getByLabel(L('Email')).fill('new.viewer@example.test')
  await page.getByLabel(L('Role')).selectOption('viewer')
  await page.getByLabel(L('Temporary password')).fill('short')
  await page.getByRole('button', { name: 'Add user' }).click()
  await page.getByText(/at least 12 characters/i).first().waitFor()
  check('add user shows the password rule next to the form', true)
  await page.getByLabel(L('Temporary password')).fill('first-temporary-pass')
  await page.getByRole('button', { name: 'Add user' }).click()
  const row = page.locator('tr', { hasText: 'new.viewer@example.test' })
  await row.waitFor()
  check('admin added new.viewer@example.test', true)
  await page.getByLabel(L('Email')).fill('new.viewer@example.test')
  await page.getByLabel(L('Temporary password')).fill('first-temporary-pass')
  await page.getByLabel(L('Name')).fill('Again')
  await page.getByRole('button', { name: 'Add user' }).click()
  await page.getByText('An account with this email already exists').waitFor()
  check('duplicate email shows the server message', true)

  // the new person signs in with the temporary password and must choose their own first
  {
    const other = await newPage()
    other.allow(401, /^\/api\/auth\/me$/)
    await other.page.goto(`${BASE}/login`)
    await signIn(other.page, 'new.viewer', 'first-temporary-pass')
    await other.page.waitForURL(`${BASE}/account`)
    check('new viewer with a temporary password lands on /account', true)
    await other.page.getByText('Choose a new password before you go on').waitFor()
    check('the account page says why', true)
    await other.page.goto(`${BASE}/models`)
    await other.page.waitForURL(`${BASE}/account`)
    check('other pages send them back to /account', true)
    await other.page.getByLabel('Current password').fill('first-temporary-pass')
    await other.page.getByLabel(L('New password')).fill('my-own-long-password')
    await other.page.getByLabel('Repeat new password').fill('my-own-long-password')
    await other.page.getByRole('button', { name: 'Change password' }).click()
    await other.page.waitForURL(`${BASE}/`)
    await other.page.getByRole('heading', { level: 1 }).first().waitFor()
    check('after changing it they reach the dashboard', (await other.page.getByRole('link', { name: 'Dashboard' }).count()) >= 1)

    // admin sets a new temporary password: the old one stops working
    other.allow(401, /^\/api\//)  // their open dashboard is signed out
    await row.getByRole('button', { name: 'Set temporary password' }).click()
    await row.getByLabel('New temporary password').fill('second-temporary-pass')
    await row.getByRole('button', { name: 'Save password' }).click()
    await row.getByText('Temporary password set').waitFor()
    check('admin set a temporary password', true)
    await other.page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
    await other.page.waitForURL(/\/login/)
    check('setting a temporary password ends that person\'s session', true)
    await other.context.close()
  }

  // an admin can't demote or deactivate themself while they are the only admin
  const mine = page.locator('tr', { hasText: 'admin@example.test' }).first()
  await mine.getByLabel('Role for admin@example.test').selectOption('viewer')
  await mine.getByText('There must always be at least one active admin').waitFor()
  check('last-admin demotion shows the message in that row', true)
  check('role select goes back to admin',
    (await mine.getByLabel('Role for admin@example.test').inputValue()) === 'admin')
  await mine.getByLabel('Active for admin@example.test').click()
  await mine.getByText('There must always be at least one active admin').waitFor()
  check('last-admin deactivation shows the message', true)
  check('active box goes back on', await mine.getByLabel('Active for admin@example.test').isChecked())

  // 380px: stacked rows, no sideways scroll
  await page.setViewportSize({ width: 380, height: 900 })
  const over = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
  check('no horizontal scroll at 380px on /users', over <= 0, `overflow ${over}`)
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/users-380.png`, fullPage: true })

  // with a second admin, demoting yourself takes effect at once: no Users link, no users page
  await page.setViewportSize({ width: 1100, height: 800 })
  await row.getByLabel('Role for new.viewer@example.test').selectOption('admin')
  await page.waitForFunction(() => [...document.querySelectorAll('tr')].some((r) =>
    r.textContent.includes('new.viewer@example.test') && r.querySelector('select')?.value === 'admin'))
  await mine.getByLabel('Role for admin@example.test').selectOption('reviewer')
  await page.getByText("Your role can't open this page").waitFor()
  check('demoting yourself closes the users page', true)
  check('demoting yourself removes the Users link', (await page.getByRole('link', { name: 'Users' }).count()) === 0)
  await context.close()
}

// account page: failed attempt listed, mismatch checked in the browser, sign out everywhere
{
  const a = await newPage()
  a.allow(401, /^\/api\/auth\/login$/)       // the wrong password
  a.allow(400, /^\/api\/account\/password$/)  // the wrong current password
  await a.page.goto(`${BASE}/login`)
  await signIn(a.page, 'viewer', 'not-the-password')
  await a.page.getByText('Email or password is wrong').waitFor()
  await signIn(a.page, 'viewer')
  await a.page.waitForURL(`${BASE}/`)
  await a.page.goto(`${BASE}/account`)
  await a.page.getByRole('heading', { name: 'Your account' }).waitFor()
  await a.page.locator('.signin.failed').first().waitFor()
  check('account page lists a failed sign-in', true)
  check('failed sign-in says failed', /failed/i.test(await a.page.locator('.signin.failed').first().innerText()))

  await a.page.getByLabel('Current password').fill('demo-password-viewer')
  await a.page.getByLabel(L('New password')).fill('a-brand-new-password')
  await a.page.getByLabel('Repeat new password').fill('a-different-password')
  await a.page.getByRole('button', { name: 'Change password' }).click()
  await a.page.getByText('The two new passwords do not match').waitFor()
  check('repeat mismatch is caught in the browser', true)
  await a.page.getByLabel('Repeat new password').fill('a-brand-new-password')
  await a.page.getByLabel('Current password').fill('wrong-current')
  await a.page.getByRole('button', { name: 'Change password' }).click()
  await a.page.getByText('Your current password is wrong').waitFor()
  check('wrong current password shows the server message', true)

  // a second browser, signed in as the same person
  const b = await newPage()
  await b.page.goto(`${BASE}/login`)
  await signIn(b.page, 'viewer')
  await b.page.waitForURL(`${BASE}/`)

  if (process.env.SHOTS) await a.page.screenshot({ path: `${process.env.SHOTS}/account-1100.png`, fullPage: true })
  await a.page.setViewportSize({ width: 380, height: 900 })
  const over = await a.page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
  check('no horizontal scroll at 380px on /account', over <= 0, `overflow ${over}`)
  if (process.env.SHOTS) await a.page.screenshot({ path: `${process.env.SHOTS}/account-380.png`, fullPage: true })

  b.allow(401, /^\/api\//)  // the other browser's open dashboard is signed out
  await a.page.getByRole('button', { name: 'Sign out everywhere' }).click()
  await a.page.waitForURL(/\/login/)
  check('sign out everywhere signs this browser out', true)
  await b.page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
  await b.page.waitForURL(/\/login/)
  check('sign out everywhere signs the other browser out', true)
  await a.context.close()
  await b.context.close()
}

// ---- the staff dashboard lists documents that expire soon
{
  const s = await newPage()
  await s.page.goto(`${BASE}/login`)
  await signIn(s.page, 'viewer')
  await s.page.waitForURL(`${BASE}/`)
  const panel = s.page.getByRole('region', { name: 'Expiring soon' })
  await panel.waitFor()
  const text = await panel.innerText()
  check('the dashboard lists the expiring insurance certificate', text.includes(sampleSub('03_edge_personal_bank_account').company.legal_name) && /Insurance certificate/.test(text) && /7 days left, 2027-03-31/.test(text), text)
  await s.page.setViewportSize({ width: 380, height: 900 })
  const over = await s.page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
  check('no horizontal scroll at 380px on the dashboard with the panel', over <= 0, `overflow ${over}`)
  if (process.env.SHOTS) await s.page.screenshot({ path: `${process.env.SHOTS}/dashboard-expiring-380.png`, fullPage: true })
  await s.context.close()
}

await browser.close()
check('no console errors', consoleErrors.length === 0, JSON.stringify(consoleErrors))
check('no unexpected refused requests', strayResponses.length === 0, JSON.stringify(strayResponses))
if (failures.length) {
  console.log(`\n${failures.length} failed: ${failures.join(', ')}`)
  process.exit(1)
}
console.log('\nall checks passed')
