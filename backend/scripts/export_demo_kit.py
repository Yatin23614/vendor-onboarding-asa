"""Export the existing synthetic scenarios as an offline presenter reference.

Run from the repository root: .venv/Scripts/python.exe backend/scripts/export_demo_kit.py
No samples, application data or expected outcomes are changed.
"""

import html
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'backend' / 'samples'
DEST = ROOT / 'demo-kit'
COUNTRIES = json.loads((ROOT / 'frontend/src/countries.json').read_text(encoding='utf-8'))
LABELS = {
    'legal_name': 'Legal company name', 'trade_name': 'Trade name', 'entity_type': 'Type of business',
    'country': 'Country of registration', 'registration_number': 'Registration number', 'website': 'Website',
    'line1': 'Registered address', 'city': 'City', 'state': 'State / region', 'postal_code': 'Postal code',
    'account_holder': 'Account holder name', 'bank_name': 'Bank name', 'account_number': 'Account number',
    'ifsc': 'IFSC code', 'iban': 'IBAN', 'swift': 'SWIFT / BIC', 'routing_number': 'ABA routing number',
    'sort_code': 'Sort code', 'name': 'Contact name', 'email': 'Contact email', 'phone': 'Contact phone',
    'pan': 'PAN', 'category': 'What you will supply', 'annual_spend_usd': 'Expected annual spend (USD)',
}


def outcome(expected):
    if expected.startswith('approved'):
        return 'Accepted'
    if expected.startswith('rejected'):
        return 'Rejected'
    return 'On hold - ' + ('send correction' if 'vendor action' in expected else 'team review')


def fields(data, country):
    own = COUNTRIES[country]
    labels = {**LABELS, **{f['key']: f['label'] for group in ('company', 'tax', 'bank') for f in own[group]}}
    for title, group in [('1. Company', 'company'), ('2. Tax', 'tax'), ('3. Bank', 'bank'),
                         ('4. Contact and spend', 'contact')]:
        entries = []
        for key, value in data.get(group, {}).items():
            if key == 'address':
                entries.extend((labels.get(k, k), str(v)) for k, v in value.items() if k != 'country')
            else:
                entries.append((labels.get(key, key), str(value)))
        if group == 'contact':
            entries.extend((LABELS[k], str(data[k])) for k in ('category', 'annual_spend_usd') if k in data)
        if entries:
            yield title, entries
    docs = [(next(d['label'] for d in own['documents'] if d['key'] == key), name)
            for key, name in data.get('documents', {}).items()]
    if docs:
        yield '5. Documents to upload', docs


def text_sheet(meta, data, country, correction=False):
    lines = [meta['title'], '=' * len(meta['title']), '',
             'SYNTHETIC DEMO DATA - presenter reference',
             'Tracker outcome: ' + ('Accepted after correction (in a fresh demo)' if correction else outcome(meta['expected'])),
             'Project expectation: ' + meta['expected'], '', meta['description'], '']
    if correction:
        lines += ['Change only the fields below on the tracking page. Upload only the replacement PDFs listed.', '']
    for title, entries in fields(data, country):
        lines += [title, '-' * len(title)] + [f'{label}: {value}' for label, value in entries] + ['']
    lines += ['Use the original filenames from this folder. Do not rename, edit or print-to-PDF the files.',
              'Choose dropdown options matching the stored values (e.g. company = Company).',
              'Optional fields not shown by the portal can be left alone; the JSON also supports staff/API demos.',
              'On format warnings, check the sample value, then press Next again to submit the intentional edge case.',
              'If a file is flagged, choose "This is correct, send it for review" to continue when available.',
              'Expected results assume the original seeded demo records, OCR available, and a fresh submission.',
              'Repeated successful submissions can be rejected as duplicates. Documents are date-sensitive.', '']
    return '\n'.join(lines)


def esc(value):
    return html.escape(str(value), quote=True)


def table(data, country, folder):
    sections = []
    for title, entries in fields(data, country):
        rows = []
        for label, value in entries:
            control = (f'<a href="{esc(folder)}/{esc(value)}" target="_blank" rel="noopener">Open PDF</a>'
                       if title.startswith('5.') else '<button type="button" class="copy">Copy</button>')
            rows.append(f'<tr><th scope="row">{esc(label)}</th><td><span class="value">{esc(value)}</span></td><td>{control}</td></tr>')
        sections.append(f'<h4>{esc(title)}</h4><table><tbody>{"".join(rows)}</tbody></table>')
    return ''.join(sections)


def main():
    DEST.mkdir(exist_ok=True)
    cards, overview = [], []
    for folder in sorted(SOURCE.iterdir()):
        if not (folder / 'meta.json').is_file():
            continue
        meta = json.loads((folder / 'meta.json').read_text(encoding='utf-8'))
        data = json.loads((folder / 'submission.json').read_text(encoding='utf-8'))
        country = data['company']['country']
        target = DEST / folder.name
        shutil.copytree(folder, target, dirs_exist_ok=True)
        (target / 'FORM DETAILS.txt').write_text(text_sheet(meta, data, country), encoding='utf-8')
        patch_path = folder / 'resubmission.json'
        patch_html = ''
        if patch_path.exists():
            patch = json.loads(patch_path.read_text(encoding='utf-8'))
            (target / 'CORRECTION.txt').write_text(text_sheet(meta, patch, country, True), encoding='utf-8')
            patch_html = '<details><summary>Correction to send next</summary>' + table(patch, country, folder.name) + '</details>'
        status = outcome(meta['expected'])
        overview.append(f"{meta['order']:02}. {meta['title']}\n    {status}\n    Folder: {folder.name}")
        cards.append(f'''<article data-kind="{esc(meta['kind'])}"><h2>{meta['order']:02}. {esc(meta['title'])}</h2>
<p class="badge">{esc(status)}</p><p>{esc(meta['description'])}</p>
<p><a href="{folder.name}/FORM%20DETAILS.txt">Plain text form details</a> · <a href="{folder.name}/submission.json">Original JSON</a></p>
<details><summary>Form values and upload files</summary>{table(data, country, folder.name)}</details>{patch_html}</article>''')
    intro = '''DEMO KIT - EXISTING PROJECT EXAMPLES

Open index.html in your browser. No server or internet is needed to read this kit.
Each numbered folder contains FORM DETAILS.txt, the original submission.json and all matching PDFs.
Where a fix is defined, CORRECTION.txt and resubmission.json describe the second attempt.
All sample values are synthetic. This is a presenter reference, not a vendor help page.

QUICK DEMO ORDER
01: Normal company -> Accepted.
03: Personal bank account -> On hold; send CORRECTION.txt values and replacement bank letter -> Accepted.
05: Borrowed GSTIN -> Rejected. Show the explanation only in the staff view.
08: Edited scan -> On hold for team review. The vendor sees no internal reason.
15: Changed signed certificate -> On hold for team review.
10: Normal German company -> Accepted (IBAN and German VAT fields).

SIGN IN (only when VO_DEMO_USERS=1)
Vendor: vendor@example.test / demo-password-vendor
Reviewer: reviewer@example.test / demo-password-reviewer
Admin: admin@example.test / demo-password-admin
Viewer: viewer@example.test / demo-password-viewer
These are the existing built-in demo accounts. Use a separate browser profile for vendor and staff.

ENTERING A SCENARIO
Sign in as Vendor -> Add your company -> choose its country FIRST.
Copy Company, Tax, Bank, Contact and spend values from FORM DETAILS.txt.
Attach the PDFs under Documents using the exact file-to-slot list; extra PDFs may be correction files.
The kit includes optional JSON fields that might not appear in the vendor form; leave those alone.
For intentional invalid values, press Next again after the format warning.
For an intentional document issue, use "This is correct, send it for review" when available.
Check and send -> Send for checking -> Track your request.
On hold can mean a vendor correction is needed or the team is reviewing it; read the next-step text.
Staff can also select these original examples from New submission without typing every field.

REPEATABLE RESULTS
Use a separate, fresh demo data folder, with the project's seeded records; do not erase real demo work.
For these fixtures, VO_TODAY=2026-11-29 gives a fixed reference date used by the project tests.
Use VO_LLM=off and VO_VERIFIERS=off for an offline demo; OCR/Tesseract must be available for scanned cases.
The supplied Docker image includes OCR. Real outside-service lookups of synthetic IDs can change results.
Accepted companies submitted again can be rejected as duplicates. Start with unused examples.
Do not edit the PDFs: their exact contents are part of the edge cases, including signature coverage.
Expected outcomes come from the project's meta.json and scenario tests, not a new promise of live results.

REGENERATE FROM THE PROJECT
From the repository root: .venv/Scripts/python.exe backend/scripts/export_demo_kit.py

ALL SCENARIOS
'''
    (DEST / 'START HERE.txt').write_text(intro + '\n\n'.join(overview) + '\n', encoding='utf-8')
    page = '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Vendor onboarding demo kit</title><style>
body{font:16px/1.6 system-ui,sans-serif;max-width:1100px;margin:32px auto;padding:0 20px;background:#f5f7fb;color:#17233b}
article,header{background:white;border:1px solid #d7deea;border-radius:14px;padding:24px;margin-bottom:20px}h1,h2{line-height:1.3}h2{font-size:22px}
a{color:#174cad}button,select{font:inherit;padding:5px 12px;cursor:pointer}summary{cursor:pointer;font-weight:650;padding:12px 0}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:9px;border-bottom:1px solid #e0e5ee;overflow-wrap:anywhere}th{width:34%;font-weight:500}.value{white-space:pre-wrap}.badge{display:inline-block;background:#edf0fa;border-radius:20px;padding:4px 14px;font-weight:600}
@media(max-width:600px){th,td{display:block;width:auto}tr{display:block;margin-bottom:16px}article,header{padding:16px}}
</style><header><h1>Vendor onboarding demo kit</h1><p>15 existing synthetic examples: 3 normal cases and 12 edge cases. Open a case, copy its values, and use its matching PDFs.</p>
<p><a href="START%20HERE.txt">Start here: accounts, instructions and demo order</a></p>
<p>Suggested order: <b>01 → 03 + correction → 05 → 08 → 15</b>. Sign in as Vendor, add your company and choose its country first. After sending, the tracker shows the outcome. Internal explanations below are for the presenter and staff.</p>
<p>Use unused examples in a fresh demo. Repeated submissions and document dates affect outcomes. Preserve the original PDF bytes.</p>
<label>Show <select id="filter"><option value="all">All examples</option><option value="happy">Normal cases</option><option value="edge">Edge cases</option></select></label><p id="notice" role="status" aria-live="polite"></p></header>
''' + ''.join(cards) + '''<script>
document.querySelector('#filter').addEventListener('change',e=>document.querySelectorAll('article').forEach(a=>a.hidden=e.target.value!=='all'&&a.dataset.kind!==e.target.value));
document.querySelectorAll('.copy').forEach(b=>b.addEventListener('click',async()=>{const text=b.closest('tr').querySelector('.value').textContent;let ok=false;try{await navigator.clipboard.writeText(text);ok=true}catch{const input=document.createElement('textarea');input.value=text;document.body.append(input);input.select();ok=document.execCommand('copy');input.remove()}document.querySelector('#notice').textContent=ok?'Copied: '+text:'Select the value and copy it with Ctrl+C.'}));
</script></html>'''
    (DEST / 'index.html').write_text(page, encoding='utf-8')
    print(f'Exported {len(cards)} scenarios to {DEST}')


if __name__ == '__main__':
    main()
