// Screenshot matrix for ADR-0004: dashboard, run and models pages, light and dark, more contrast and
// reduced motion, desktop and 380px phone. For a person to look at, not pixel-exact assertions:
// glass renders differently per GPU. Needs the server running on :8000 with a few runs, started with
// VO_DEMO_USERS=1 VO_COOKIE_SECURE=0 (the script signs in as the demo admin first).
//
//   node frontend/scripts/screenshots.cjs [out-dir]
const fs = require('fs');
const { chromium } = require('playwright');
const COUNTRY_TABLE = JSON.parse(fs.readFileSync(require('path').join(__dirname, '../src/countries.json'), 'utf8'));
const OUT = process.argv[2] || 'frontend/screenshots';
fs.mkdirSync(OUT, { recursive: true });
(async () => {
  const b = await chromium.launch();
  const errors = [];
  // Sign in once as the demo admin; every page below reuses the session cookie.
  const boot = await b.newContext();
  const login = await boot.request.post('http://localhost:8000/api/auth/login', {
    data: { email: 'admin@example.test', password: 'demo-password-admin' },
  });
  if (!login.ok()) throw new Error('admin sign-in failed: ' + login.status());
  const { csrf } = await login.json();
  const state = await boot.storageState();
  // The demo vendor, for the portal pages (the server needs VO_DEMO_USERS=1).
  const vboot = await b.newContext();
  const vlogin = await vboot.request.post('http://localhost:8000/api/auth/login', {
    data: { email: 'vendor@example.test', password: 'demo-password-vendor' },
  });
  if (!vlogin.ok()) throw new Error('vendor sign-in failed: ' + vlogin.status());
  const vcsrf = (await vlogin.json()).csrf;
  const vstate = await vboot.storageState();
  const shot = async (name, url, opts) => {
    const { act, vendor, ...ctxOpts } = opts;
    const ctx = await b.newContext(ctxOpts.signedOut ? ctxOpts : { ...ctxOpts, storageState: vendor ? vstate : state });
    const p = await ctx.newPage();
    p.on('console', m => m.type() === 'error' && errors.push(name + ': ' + m.text()));
    await p.goto('http://localhost:8000' + url); await p.waitForTimeout(900);
    if (act) { await act(p); await p.waitForTimeout(300); }
    const over = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    await p.screenshot({ path: `${OUT}/${name}.png`, fullPage: opts.full !== false });
    console.log(name, 'overflow', over); await ctx.close();
  };
  const runs = await (await boot.request.get('http://localhost:8000/api/runs')).json();
  const konkan = runs.find(r => r.vendor_name.startsWith('Konkan')).id;
  const copper = runs.find(r => r.vendor_name.startsWith('Coromandel')).id;
  const desk = { viewport: { width: 1280, height: 860 } };
  await shot('dash-light', '/', desk);
  await shot('run-light', '/runs/' + konkan, desk);
  await shot('run-copper', '/runs/' + copper, desk);
  await shot('models-light', '/models', desk);
  await shot('users-light', '/users', desk);
  await shot('account-light', '/account', desk);
  await shot('login-light', '/login', { ...desk, signedOut: true });
  await shot('login-dark', '/login', { ...desk, colorScheme: 'dark', signedOut: true });
  await shot('login-phone', '/login', { viewport: { width: 380, height: 800 }, signedOut: true });
  await shot('login-contrast', '/login', { ...desk, contrast: 'more', signedOut: true });
  await shot('users-dark', '/users', { ...desk, colorScheme: 'dark' });
  await shot('users-phone', '/users', { viewport: { width: 380, height: 800 } });
  await shot('users-contrast', '/users', { ...desk, contrast: 'more' });
  await shot('account-dark', '/account', { ...desk, colorScheme: 'dark' });
  await shot('account-phone', '/account', { viewport: { width: 380, height: 800 } });
  await shot('account-contrast', '/account', { ...desk, contrast: 'more' });
  await shot('dash-contrast', '/', { ...desk, contrast: 'more' });
  await shot('dash-dark', '/', { ...desk, colorScheme: 'dark' });
  await shot('run-dark', '/runs/' + konkan, { ...desk, colorScheme: 'dark' });
  await shot('dash-phone', '/', { viewport: { width: 380, height: 800 }, full: false });
  await shot('run-phone', '/runs/' + konkan, { viewport: { width: 380, height: 800 } });
  await shot('run-contrast', '/runs/' + konkan, { ...desk, contrast: 'more', reducedMotion: 'reduce' });
  // vendor portal: one submission that needs a correction and one that is approved, then the form at two steps
  const SAMPLES = require('path').join(__dirname, '../../backend/samples');
  const send = async (sample) => {
    const sub = JSON.parse(fs.readFileSync(`${SAMPLES}/${sample}/submission.json`, 'utf8'));
    const multipart = { submission: JSON.stringify({ ...sub, documents: undefined }) };
    for (const [type, file] of Object.entries(sub.documents)) {
      multipart[type] = { name: file, mimeType: 'application/pdf', buffer: fs.readFileSync(`${SAMPLES}/${sample}/${file}`) };
    }
    const r = await vboot.request.post('http://localhost:8000/api/portal/runs', { headers: { 'X-CSRF-Token': vcsrf }, multipart });
    if (!r.ok()) throw new Error('portal submit failed: ' + r.status());
    return (await r.json()).run_id;
  };
  const okRun = await send('01_happy_india');
  const fixRun = await send('03_edge_personal_bank_account');
  const waitWord = async (id, word) => {
    for (let i = 0; i < 90; i++) {
      const r = await (await vboot.request.get('http://localhost:8000/api/portal/runs/' + id)).json();
      if (r.status_word === word) return;
      await new Promise(res => setTimeout(res, 1000));
    }
    throw new Error('never reached ' + word);
  };
  await waitWord(okRun, 'Approved');
  await waitWord(fixRun, 'We need something from you');
  const happy = JSON.parse(fs.readFileSync(`${SAMPLES}/01_happy_india/submission.json`, 'utf8'));
  const toReview = async (p) => {
    // A required field's label ends in a star: match the name with or without it.
    const f = (label, v) => p.getByLabel(new RegExp(`^${label}( \\*)?$`)).fill(String(v));
    await p.getByLabel('Country of registration').selectOption(happy.company.country);  // first and required (ADR-0011)
    await f('Legal company name', happy.company.legal_name); await f('Registered address', happy.company.address.line1);
    await f('City', happy.company.address.city); await f('Postal code', happy.company.address.postal_code);
    await p.getByRole('button', { name: 'Next' }).click();
    await f('GSTIN', happy.tax.tax_id); await f('PAN', happy.tax.pan);
    await p.getByRole('button', { name: 'Next' }).click();
    await f('Account holder name', happy.bank.account_holder); await f('Account number', happy.bank.account_number);
    await f('IFSC code', happy.bank.ifsc);
    await p.getByRole('button', { name: 'Next' }).click();
    await f('Contact person', happy.contact.name); await f('Contact email', happy.contact.email);
    await p.getByLabel('What will you supply?').selectOption('logistics');
    await p.getByRole('button', { name: 'Next' }).click();
    // The document boxes carry the country's own names (frontend/src/countries.json).
    for (const d of COUNTRY_TABLE[happy.company.country].documents) {
      await p.getByLabel(new RegExp(`^${d.label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}( \\*)?$`)).setInputFiles(`${SAMPLES}/01_happy_india/${happy.documents[d.key]}`);
    }
    await p.getByRole('button', { name: 'Next' }).click();
  };
  const emptyNext = async (p) => { await p.getByLabel('Legal company name').fill(''); await p.getByRole('button', { name: 'Next' }).click(); };
  const modes = { light: desk, dark: { ...desk, colorScheme: 'dark' }, contrast: { ...desk, contrast: 'more' }, phone: { viewport: { width: 380, height: 800 } } };
  for (const [mode, o] of Object.entries(modes)) {
    await shot('portal-home-' + mode, '/portal', { ...o, vendor: true });
    await shot('portal-new-company-' + mode, '/portal/new', { ...o, vendor: true, act: emptyNext });
    await shot('portal-new-review-' + mode, '/portal/new', { ...o, vendor: true, act: toReview });
    await shot('portal-run-' + mode, '/portal/runs/' + okRun, { ...o, vendor: true });
    await shot('portal-fix-' + mode, '/portal/runs/' + fixRun, { ...o, vendor: true });
  }
  // mid-run
  const ctx = await b.newContext({ ...desk, storageState: state });
  const p = await ctx.newPage();
  const r = await (await boot.request.post('http://localhost:8000/api/runs/sample/02_happy_india_scanned',
    { headers: { 'X-CSRF-Token': csrf } })).json();
  await p.goto('http://localhost:8000/runs/' + r.run_id); await p.waitForTimeout(1400);
  await p.screenshot({ path: '' + OUT + '/run-live.png' });
  console.log('errors', errors);
  await b.close();
})();
