import datetime
import json
from concurrent.futures import ThreadPoolExecutor
from email import policy
from email.parser import Parser
from urllib.parse import urlsplit, parse_qs

import pytest

from app import auth, db, password_reset

EMAIL = 'recovery@example.test'
OLD = 'old-password-for-testing'
NEW = 'new-password-for-testing'


@pytest.fixture
def account(monkeypatch):
    monkeypatch.setenv('VO_PASSWORD_RESET_DELIVERY', 'file')
    monkeypatch.setenv('VO_PUBLIC_URL', 'http://localhost:8000')
    return auth.create_user(EMAIL, 'Recovery User', 'admin', OLD, actor='test')


def request_link(api):
    response = api.post('/api/auth/forgot-password', json={'email': EMAIL})
    assert response.status_code == 200
    mail = max((db.VAR / 'password-reset-mail').glob('*.eml'), key=lambda p: p.stat().st_mtime_ns)
    message = Parser(policy=policy.default).parsestr(mail.read_text(encoding='utf-8'))
    link = next(line for line in message.get_content().splitlines() if line.startswith('http'))
    token = parse_qs(urlsplit(link).fragment)['token'][0]
    assert token not in response.text
    return token, link


def test_reset_changes_password_revokes_sessions_and_cannot_be_reused(api, account):
    login = api.post('/api/auth/login', json={'email': EMAIL, 'password': OLD})
    assert login.status_code == 200
    token, link = request_link(api)
    assert link.startswith('http://localhost:8000/reset-password#token=')
    stored = db.conn().execute('SELECT token_hash FROM password_resets').fetchone()[0]
    assert stored == auth._hash_token(token) and token != stored
    response = api.post('/api/auth/reset-password', json={'token': token, 'password': NEW})
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    assert api.get('/api/auth/me').status_code == 401
    assert db.conn().execute('SELECT COUNT(*) FROM sessions').fetchone()[0] == 0
    assert api.post('/api/auth/reset-password', json={'token': token, 'password': OLD}).status_code == 422
    assert api.post('/api/auth/login', json={'email': EMAIL, 'password': OLD}).status_code == 401
    assert api.post('/api/auth/login', json={'email': EMAIL, 'password': NEW}).status_code == 200
    audit = json.dumps([dict(r) for r in db.conn().execute('SELECT action, detail FROM audit').fetchall()])
    assert token not in audit and OLD not in audit and NEW not in audit


def test_unknown_disabled_and_demo_accounts_get_the_same_response(api, account):
    expected = api.post('/api/auth/forgot-password', json={'email': EMAIL}).json()
    for email in ('unknown@example.test', 'admin@example.test'):
        assert api.post('/api/auth/forgot-password', json={'email': email}).json() == expected
    # Use a second active admin so deactivation doesn't violate the last-admin rule.
    auth.create_user('other@example.test', 'Other Admin', 'admin', OLD, actor='test')
    auth.update_user(account['id'], None, None, False, actor='test')
    assert api.post('/api/auth/forgot-password', json={'email': EMAIL}).json() == expected
    assert db.conn().execute('SELECT COUNT(*) FROM password_resets').fetchone()[0] == 0


def test_expired_tokens_and_password_rules(api, account, monkeypatch):
    token, _ = request_link(api)
    for value in ('short', EMAIL):
        assert api.post('/api/auth/reset-password', json={'token': token, 'password': value}).status_code == 422
    now = auth._now()
    monkeypatch.setattr(auth, '_now', lambda: now + datetime.timedelta(minutes=31))
    assert api.post('/api/auth/reset-password', json={'token': token, 'password': NEW}).status_code == 422
    assert auth.verify_password(OLD, auth.get_user(account['id'])['password_hash'])


def test_new_request_and_other_password_changes_invalidate_links(api, account):
    first, _ = request_link(api)
    second, _ = request_link(api)
    assert first != second
    assert api.post('/api/auth/reset-password', json={'token': first, 'password': NEW}).status_code == 422
    auth.set_password(account['id'], NEW, actor='test')
    assert api.post('/api/auth/reset-password', json={'token': second, 'password': OLD}).status_code == 422


def test_request_limits_do_not_disclose_account_existence(api, account):
    responses = [api.post('/api/auth/forgot-password', json={'email': EMAIL}) for _ in range(4)]
    assert len({r.text for r in responses}) == 1
    assert len(list((db.VAR / 'password-reset-mail').glob('*.eml'))) == 3
    for _ in range(16):
        assert api.post('/api/auth/forgot-password', json={'email': 'unknown@example.test'}).status_code == 200
    assert api.post('/api/auth/forgot-password', json={'email': EMAIL}).status_code == 429


def test_only_one_concurrent_reset_succeeds(api, account):
    token, _ = request_link(api)
    def attempt(_):
        try:
            password_reset.reset(token, NEW)
            return 'ok'
        except auth.AuthError:
            return 'invalid'
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, range(2))) == ['invalid', 'ok']


def test_auto_delivery_is_local_only_and_never_returns_token(api, account, monkeypatch):
    monkeypatch.setenv('VO_PASSWORD_RESET_DELIVERY', 'auto')
    monkeypatch.delenv('VO_SMTP_HOST', raising=False)
    token, _ = request_link(api)
    assert auth._hash_token(token) == db.conn().execute('SELECT token_hash FROM password_resets').fetchone()[0]
    monkeypatch.setenv('VO_PUBLIC_URL', 'https://portal.example.test')
    response = api.post('/api/auth/forgot-password', json={'email': EMAIL})
    assert response.status_code == 200 and response.json() == {'message': password_reset.MESSAGE}
    assert db.conn().execute('SELECT COUNT(*) FROM password_resets').fetchone()[0] == 0
    assert len(list((db.VAR / 'password-reset-mail').glob('*.eml'))) == 1


def test_smtp_delivery_uses_tls_and_configured_origin(api, account, monkeypatch):
    monkeypatch.setenv('VO_PASSWORD_RESET_DELIVERY', 'smtp')
    monkeypatch.setenv('VO_SMTP_HOST', 'smtp.example.test')
    monkeypatch.setenv('VO_SMTP_FROM', 'no-reply@example.test')
    monkeypatch.setenv('VO_SMTP_USER', 'smtp-user')
    monkeypatch.setenv('VO_SMTP_PASSWORD', 'smtp-secret')
    monkeypatch.setenv('VO_PUBLIC_URL', 'https://portal.example.test')
    calls = []
    class SMTP:
        def __init__(self, host, port, **kwargs): calls.append((host, port))
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def starttls(self, **kwargs): calls.append('tls')
        def login(self, *args): calls.append('login')
        def send_message(self, message): calls.append(message)
    monkeypatch.setattr(password_reset.smtplib, 'SMTP', SMTP)
    response = api.post('/api/auth/forgot-password', json={'email': EMAIL}, headers={'Host': 'evil.example.test'})
    assert response.status_code == 200
    assert calls[:3] == [('smtp.example.test', 587), 'tls', 'login']
    assert 'https://portal.example.test/reset-password#token=' in calls[3].get_content()
    assert 'evil.example.test' not in calls[3].get_content()


@pytest.mark.parametrize('role', ('admin', 'reviewer', 'viewer', 'vendor'))
def test_recovery_routes_do_not_require_a_session_or_csrf(as_role, role):
    client = as_role(role)
    client.headers.pop('X-CSRF-Token', None)
    assert client.post('/api/auth/forgot-password', json={'email': 'unknown@example.test'}).status_code == 200
    response = client.post('/api/auth/reset-password', json={'token': 'x' * 43, 'password': NEW})
    assert response.status_code == 422 and response.json()['detail'] == password_reset.INVALID
