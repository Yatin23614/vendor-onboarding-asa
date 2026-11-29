// Screenshot matrix for ADR-0004: dashboard, run and models pages, light and dark, more contrast and
// reduced motion, desktop and 380px phone. For a person to look at, not pixel-exact assertions:
// glass renders differently per GPU. Needs the server running on :8000 with a few runs.
//
//   node frontend/scripts/screenshots.cjs [out-dir]
const fs = require('fs');
const { chromium } = require('playwright');
const OUT = process.argv[2] || 'frontend/screenshots';
fs.mkdirSync(OUT, { recursive: true });
(async () => {
  const b = await chromium.launch();
  const errors = [];
  const shot = async (name, url, opts) => {
    const p = await b.newPage(opts);
    p.on('console', m => m.type() === 'error' && errors.push(name + ': ' + m.text()));
    await p.goto('http://localhost:8000' + url); await p.waitForTimeout(900);
    const over = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    await p.screenshot({ path: `${OUT}/${name}.png`, fullPage: opts.full !== false });
    console.log(name, 'overflow', over); await p.close();
  };
  const runs = await (await fetch('http://localhost:8000/api/runs')).json();
  const kestrel = runs.find(r => r.vendor_name.startsWith('Kestrel')).id;
  const copper = runs.find(r => r.vendor_name.startsWith('Copperfield')).id;
  const desk = { viewport: { width: 1280, height: 860 } };
  await shot('dash-light', '/', desk);
  await shot('run-light', '/runs/' + kestrel, desk);
  await shot('run-copper', '/runs/' + copper, desk);
  await shot('models-light', '/models', desk);
  await shot('dash-dark', '/', { ...desk, colorScheme: 'dark' });
  await shot('run-dark', '/runs/' + kestrel, { ...desk, colorScheme: 'dark' });
  await shot('dash-phone', '/', { viewport: { width: 380, height: 800 }, full: false });
  await shot('run-phone', '/runs/' + kestrel, { viewport: { width: 380, height: 800 } });
  await shot('run-contrast', '/runs/' + kestrel, { ...desk, contrast: 'more', reducedMotion: 'reduce' });
  // mid-run
  const p = await b.newPage(desk);
  const r = await (await fetch('http://localhost:8000/api/runs/sample/02_happy_germany_scanned', { method: 'POST' })).json();
  await p.goto('http://localhost:8000/runs/' + r.run_id); await p.waitForTimeout(1400);
  await p.screenshot({ path: '' + OUT + '/run-live.png' });
  console.log('errors', errors);
  await b.close();
})();
