// Screenshot matrix for ADR-0004: dashboard, run and models pages, light and dark, more contrast and
// reduced motion, desktop and 380px phone. For a person to look at, not pixel-exact assertions:
// glass renders differently per GPU. Needs the server running on :8000 with a few runs, started with
// VO_DEMO_USERS=1 VO_COOKIE_SECURE=0 (the script signs in as the demo admin first).
//
//   node frontend/scripts/screenshots.cjs [out-dir]
const fs = require('fs');
const { chromium } = require('playwright');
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
  const shot = async (name, url, opts) => {
    const ctx = await b.newContext(opts.signedOut ? opts : { ...opts, storageState: state });
    const p = await ctx.newPage();
    p.on('console', m => m.type() === 'error' && errors.push(name + ': ' + m.text()));
    await p.goto('http://localhost:8000' + url); await p.waitForTimeout(900);
    const over = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    await p.screenshot({ path: `${OUT}/${name}.png`, fullPage: opts.full !== false });
    console.log(name, 'overflow', over); await ctx.close();
  };
  const runs = await (await boot.request.get('http://localhost:8000/api/runs')).json();
  const kestrel = runs.find(r => r.vendor_name.startsWith('Kestrel')).id;
  const copper = runs.find(r => r.vendor_name.startsWith('Copperfield')).id;
  const desk = { viewport: { width: 1280, height: 860 } };
  await shot('dash-light', '/', desk);
  await shot('run-light', '/runs/' + kestrel, desk);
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
  await shot('run-dark', '/runs/' + kestrel, { ...desk, colorScheme: 'dark' });
  await shot('dash-phone', '/', { viewport: { width: 380, height: 800 }, full: false });
  await shot('run-phone', '/runs/' + kestrel, { viewport: { width: 380, height: 800 } });
  await shot('run-contrast', '/runs/' + kestrel, { ...desk, contrast: 'more', reducedMotion: 'reduce' });
  // mid-run
  const ctx = await b.newContext({ ...desk, storageState: state });
  const p = await ctx.newPage();
  const r = await (await boot.request.post('http://localhost:8000/api/runs/sample/02_happy_germany_scanned',
    { headers: { 'X-CSRF-Token': csrf } })).json();
  await p.goto('http://localhost:8000/runs/' + r.run_id); await p.waitForTimeout(1400);
  await p.screenshot({ path: '' + OUT + '/run-live.png' });
  console.log('errors', errors);
  await b.close();
})();
