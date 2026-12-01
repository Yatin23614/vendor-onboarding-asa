// Browser check for sign-in, route guards and role-aware navigation.
// Start the server first:
//   cd backend && VO_VAR_DIR=/some/dir VO_DEMO_USERS=1 VO_COOKIE_SECURE=0 ../.venv/bin/python -m uvicorn app.main:app --port 8000
// Then: node frontend/scripts/e2e_auth.mjs   (set VO_VAR_DIR to the same folder; default backend/var)
// The vendor email is unique per run, but sign-up allows 5 attempts per IP per hour (this run uses 3), and the
// "users page" block adds new.viewer@example.test, so use a fresh VO_VAR_DIR for a clean re-run.
// The Users-page vendor checks (and the vendor temporary-password check) depend on the sign-up block before them.
import { createRequire } from 'node:module'
import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
const { chromium } = createRequire(import.meta.url)('playwright')
import { safeNext } from '../src/safeNext.js'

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
  const made = await context.request.post(`${BASE}/api/runs/sample/02_happy_germany_scanned`, {
    headers: { 'X-CSRF-Token': csrf },
  })
  runId = (await made.json()).run_id
  await context.close()
}
check('made a run to look at', !!runId)

// signed out -> login with next, then back
{
  const { context, page, allow } = await newPage()
  await page.goto(`${BASE}/runs/${runId}`)
  await page.waitForURL(/\/login\?next=/)
  check('signed out lands on login with next',
    new URL(page.url()).searchParams.get('next') === `/runs/${runId}`, page.url())
  await signIn(page, 'viewer')
  await page.waitForURL(`${BASE}/runs/${runId}`)
  check('viewer returns to the run', page.url() === `${BASE}/runs/${runId}`)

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
    await page.getByLabel('Email', { exact: true }).fill(email)
    await page.getByLabel('Password', { exact: true }).fill(password)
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
  await page.getByRole('heading', { name: 'Your company' }).waitFor()
  check('sign-up lands on /portal', true)
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/portal-380.png`, fullPage: true })

  // vendor navigation: only Your company and Account, on top and on the phone bar
  const links = await page.locator('nav a').evaluateAll((els) => els.map((e) => e.textContent.trim()))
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
  await dup.page.getByLabel('Email', { exact: true }).fill(VENDOR_EMAIL)
  await dup.page.getByLabel('Password', { exact: true }).fill('a-long-enough-password')
  await dup.page.getByLabel('Repeat password').fill('a-long-enough-password')
  await dup.page.getByRole('button', { name: 'Create account' }).click()
  await dup.page.getByText('An account with this email already exists. Sign in instead.').waitFor()
  check('a duplicate shows the 409 text', true)
  check('the sign-up button is back after an error', await dup.page.getByRole('button', { name: 'Create account' }).isEnabled())
  await dup.context.close()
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
  await page.getByRole('heading', { name: 'Your company' }).waitFor()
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

  await page.getByLabel('Name', { exact: true }).fill('New Viewer')
  await page.getByLabel('Email', { exact: true }).fill('new.viewer@example.test')
  await page.getByLabel('Role', { exact: true }).selectOption('viewer')
  await page.getByLabel('Temporary password', { exact: true }).fill('short')
  await page.getByRole('button', { name: 'Add user' }).click()
  await page.getByText(/at least 12 characters/i).first().waitFor()
  check('add user shows the password rule next to the form', true)
  await page.getByLabel('Temporary password', { exact: true }).fill('first-temporary-pass')
  await page.getByRole('button', { name: 'Add user' }).click()
  const row = page.locator('tr', { hasText: 'new.viewer@example.test' })
  await row.waitFor()
  check('admin added new.viewer@example.test', true)
  await page.getByLabel('Email', { exact: true }).fill('new.viewer@example.test')
  await page.getByLabel('Temporary password', { exact: true }).fill('first-temporary-pass')
  await page.getByLabel('Name', { exact: true }).fill('Again')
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
    await other.page.getByLabel('New password', { exact: true }).fill('my-own-long-password')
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
  await a.page.getByLabel('New password', { exact: true }).fill('a-brand-new-password')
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

await browser.close()
check('no console errors', consoleErrors.length === 0, JSON.stringify(consoleErrors))
check('no unexpected refused requests', strayResponses.length === 0, JSON.stringify(strayResponses))
if (failures.length) {
  console.log(`\n${failures.length} failed: ${failures.join(', ')}`)
  process.exit(1)
}
console.log('\nall checks passed')
