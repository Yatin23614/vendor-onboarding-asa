"""Fixed vendor-facing progress labels; never return check reasons or evidence."""

from app import checks, countries, db


def progress(run: dict) -> dict:
    sub = db.loads(run['submission']) or {}
    events = db.conn().execute(
        "SELECT stage, data FROM events WHERE run_id = ? AND state = 'done' ORDER BY id", (run['id'],)
    ).fetchall()
    done = {e['stage'] for e in events}
    items = [c for e in events for c in (db.loads(e['data']) or {}).get('checks', [])]
    # A staff decision can supersede the automated checks.
    outcome = {'approved': 'Accepted', 'rejected': 'Rejected', 'pending': 'On hold',
               'error': 'On hold'}.get(run['status'], 'In progress')

    def state(rows, finished):
        if any(c.get('result') == 'failed' and c.get('severity') == 'fixable' for c in rows):
            return 'Needs correction'
        if any(c.get('result') in ('review', 'failed') for c in rows):
            return 'Under review'
        if finished and any(c.get('result') == 'passed' for c in rows):
            return 'Cleared'
        return 'In progress' if rows else 'Waiting'

    country = (sub.get('company') or {}).get('country')
    documents = sub.get('documents') or {}
    keys = set(checks.required_documents(sub)) | (set(documents) & set(countries.doc_types(country)))
    docs = []
    for key in countries.doc_types(country):
        if key not in keys:
            continue
        extra_ids = {'bank_letter': {'bank_letter_date', 'bank_letter_details'},
                     'insurance_certificate': {'insurance_expiry'}}.get(key, set())
        rows = [c for c in items if c.get('id', '').endswith(':' + key)
                or c.get('id') in extra_ids]
        # These checks refer to document fields rather than its slot.
        if key == 'tax_certificate':
            rows += [c for c in items if c.get('id') == 'tax_id:certificate']
        status = state(rows, 'risk' in done)
        if key not in documents:
            status = 'Missing'
        elif status == 'Waiting':
            status = 'Received'
        if run['status'] == 'approved':
            status = 'Cleared' if key in documents else 'Not provided'
        docs.append({'key': key, 'label': countries.doc_label(country, key), 'status': status})
    steps = [{'label': 'Registration received', 'status': 'Cleared'}]
    for label, stages in [('Required details', {'completeness'}),
                          ('Detail formats', {'formats'}),
                          ('Details match documents', {'cross_check'})]:
        rows = [c for c in items if c.get('stage') in stages]
        steps.append({'label': label, 'status': 'Cleared' if run['status'] == 'approved'
                      else state(rows, stages <= done)})
    return {'outcome': outcome, 'steps': steps, 'documents': docs}
