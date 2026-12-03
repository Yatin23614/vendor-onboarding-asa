from app import db, tracking
from app.pet.guard import BANNED
import json
import pytest


def run(status='running'):
    return {'id': 'R-TRACK', 'status': status, 'submission': json.dumps({
        'company': {'country': 'IN', 'entity_type': 'sole_proprietor'},
        'documents': {'tax_certificate': 'D-1', 'bank_letter': 'D-2'}})}


def event(stage, items):
    with db.transaction() as conn:
        conn.execute('INSERT INTO events (run_id, at, stage, state, data) VALUES (?,?,?,?,?)',
                     ('R-TRACK', db.now(), stage, 'done', json.dumps({'checks': items})))


def check(ident, result='passed', severity='info', stage='documents'):
    return {'id': ident, 'result': result, 'severity': severity, 'stage': stage,
            'reason': 'INTERNAL SECRET', 'evidence': {'score': .98}}


@pytest.mark.parametrize('status,outcome', [('running', 'In progress'), ('pending', 'On hold'),
    ('error', 'On hold'), ('approved', 'Accepted'), ('rejected', 'Rejected')])
def test_outcomes_and_safe_contract(status, outcome):
    data = tracking.progress(run(status))
    assert data['outcome'] == outcome
    assert all(set(d) == {'key', 'label', 'status'} for d in data['documents'])
    assert not BANNED.search(json.dumps(data))
    assert 'INTERNAL SECRET' not in json.dumps(data)


def test_documents_wait_until_checks_complete_and_do_not_hide_attention():
    event('documents', [check('doc_type:tax_certificate'), check('doc_type:bank_letter')])
    assert tracking.progress(run())['documents'][0]['status'] == 'In progress'
    event('cross_check', [check('name:tax_certificate', stage='cross_check')])
    assert tracking.progress(run())['documents'][0]['status'] == 'In progress'
    event('risk', [])
    assert tracking.progress(run())['documents'][0]['status'] == 'Cleared'
    event('risk', [check('file_reuse:tax_certificate', 'review', 'review', 'risk')])
    data = tracking.progress(run('pending'))
    assert data['documents'][0]['status'] == 'Under review'
    assert 'file_reuse' not in json.dumps(data) and 'INTERNAL SECRET' not in json.dumps(data)


def test_missing_and_correction():
    data = run('pending')
    data['submission'] = json.dumps({'company': {'country': 'IN'}})
    assert all(d['status'] == 'Missing' for d in tracking.progress(data)['documents'])
    event('documents', [check('doc_type:bank_letter', 'failed', 'fixable')])
    assert tracking.progress(run('pending'))['documents'][1]['status'] == 'Needs correction'


def test_bank_detail_review_is_not_marked_cleared():
    event('documents', [check('doc_type:bank_letter')])
    event('risk', [check('bank_letter_details', 'review', 'review', 'risk')])
    assert tracking.progress(run('pending'))['documents'][1]['status'] == 'Under review'
    # Staff can accept a request after resolving the outstanding checks.
    assert tracking.progress(run('approved'))['documents'][1]['status'] == 'Cleared'
