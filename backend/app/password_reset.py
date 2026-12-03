"""Password recovery: fixed responses, bounded requests, hashed one-use credentials."""

import datetime
import logging
import os
import secrets
import smtplib
import ssl
from email.message import EmailMessage
from urllib.parse import urlsplit

from app import auth, db, site

log = logging.getLogger(__name__)
LIFETIME = datetime.timedelta(minutes=30)
MESSAGE = 'If an active account matches this email, a password reset has been requested. Check your email or contact your administrator.'
INVALID = 'This reset link is invalid or has expired. Request a new one.'


def _lock_user(c, user_id):
    if isinstance(c, db.PgConnection):
        c.execute('SELECT id FROM users WHERE id = ? FOR UPDATE', (user_id,))


def _limit(c, scope, value, maximum, now):
    hour = now.replace(minute=0, second=0, microsecond=0)
    bucket = scope + ':' + auth._hash_token(value) + ':' + auth._stamp(hour)
    count = c.execute(
        'INSERT INTO password_reset_limits (bucket, attempts, expires_at) VALUES (?, 1, ?) '
        'ON CONFLICT (bucket) DO UPDATE SET attempts = password_reset_limits.attempts + 1 RETURNING attempts',
        (bucket, auth._stamp(hour + datetime.timedelta(hours=1)))).fetchone()[0]
    return count <= maximum


def rate_limit(ip, scope='request'):
    now = auth._now()
    with db.transaction() as c:
        c.execute('DELETE FROM password_reset_limits WHERE expires_at < ?', (auth._stamp(now),))
        allowed = _limit(c, scope, ip or 'unknown', 20 if scope == 'request' else 30, now)
    if not allowed:
        raise auth.LockedOut('Too many password reset attempts. Try again in an hour.')


def request_reset(email):
    """Return delivery arguments only to the server, never to the HTTP caller."""
    email = auth.normalise_email(email)
    now = auth._now()
    with db.transaction() as c:
        c.execute('DELETE FROM password_resets WHERE expires_at <= ?', (auth._stamp(now),))
        allowed = _limit(c, 'email', email, 3, now)
        user = auth.find_user(email)
        if not allowed or not user or not user['active'] or email in auth.DEMO_EMAILS:
            return None
        _lock_user(c, user['id'])
        if not auth.get_user(user['id'])['active']:
            return None
        token = secrets.token_urlsafe(32)
        c.execute('DELETE FROM password_resets WHERE user_id = ?', (user['id'],))
        c.execute('INSERT INTO password_resets (token_hash, user_id, expires_at) VALUES (?, ?, ?)',
                  (auth._hash_token(token), user['id'], auth._stamp(now + LIFETIME)))
    # The fragment is not sent to the server or included in access logs / Referer headers.
    return email, token, site.public_url() + '/reset-password#token=' + token


def _message(email, link):
    message = EmailMessage()
    message['Subject'] = 'Reset your vendor onboarding password'
    message['To'] = email
    message['From'] = os.environ.get('VO_SMTP_FROM') or 'no-reply@localhost'
    message.set_content('Use this link to choose a new password:\n\n' + link +
                        '\n\nThis link expires in 30 minutes and can be used once. '
                        'If you did not request it, ignore this message. Your password has not changed.\n')
    return message


def deliver(email, token, link):
    try:
        message = _message(email, link)
        mode = os.environ.get('VO_PASSWORD_RESET_DELIVERY', 'auto')
        host = os.environ.get('VO_SMTP_HOST', '')
        local = urlsplit(site.public_url()).hostname in ('localhost', '127.0.0.1', '::1')
        if mode == 'file' or (mode == 'auto' and not host and local and os.environ.get('VO_COOKIE_SECURE') == '0'):
            folder = db.VAR / 'password-reset-mail'
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            # These private development messages are not served by an API.
            cutoff = auth._now().timestamp() - LIFETIME.total_seconds()
            for old in folder.glob('*.eml'):
                if old.stat().st_mtime < cutoff:
                    old.unlink(missing_ok=True)
            path = folder / (secrets.token_hex(16) + '.eml')
            with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as out:
                out.write(message.as_string())
            return
        if mode not in ('auto', 'smtp') or not host or not os.environ.get('VO_SMTP_FROM'):
            raise ValueError('Reset email delivery is not configured')
        security = os.environ.get('VO_SMTP_SECURITY', 'starttls')
        if security not in ('starttls', 'ssl', 'plain'):
            raise ValueError('Invalid SMTP security mode')
        if security == 'plain' and host not in ('localhost', '127.0.0.1', '::1'):
            raise ValueError('Plain SMTP is only supported for a local mail server')
        port = int(os.environ.get('VO_SMTP_PORT') or (465 if security == 'ssl' else 587))
        smtp_type = smtplib.SMTP_SSL if security == 'ssl' else smtplib.SMTP
        kwargs = {'context': ssl.create_default_context()} if security == 'ssl' else {}
        with smtp_type(host, port, timeout=10, **kwargs) as smtp:
            if security == 'starttls':
                smtp.starttls(context=ssl.create_default_context())
            if os.environ.get('VO_SMTP_USER'):
                smtp.login(os.environ['VO_SMTP_USER'], os.environ.get('VO_SMTP_PASSWORD', ''))
            smtp.send_message(message)
    except Exception:
        # No recipients, credentials, links or SMTP exception text in public logs.
        log.warning('Password reset delivery failed. Check the configured reset delivery settings.')
        db.conn().execute('DELETE FROM password_resets WHERE token_hash = ?', (auth._hash_token(token),))


def reset(token, password):
    digest = auth._hash_token(token)
    # Hash outside the transaction so the write lock stays short.
    auth.check_password_rules(password, '')
    password_hash = auth.hash_password(password)
    with db.transaction() as c:
        candidate = c.execute('SELECT user_id FROM password_resets WHERE token_hash = ?', (digest,)).fetchone()
        if candidate:
            _lock_user(c, candidate[0])
        row = c.execute('DELETE FROM password_resets WHERE token_hash = ? AND expires_at > ? RETURNING user_id',
                        (digest, auth._stamp(auth._now()))).fetchone()
        user = auth.get_user(row[0]) if row else None
        if not user or not user['active'] or user['email'] in auth.DEMO_EMAILS:
            raise auth.AuthError(INVALID)
        auth.check_password_rules(password, user['email'])
        c.execute('UPDATE users SET password_hash = ?, password_changed_at = ?, must_change_password = 0 WHERE id = ?',
                  (password_hash, auth._stamp(auth._now()), user['id']))
        c.execute('DELETE FROM password_resets WHERE user_id = ?', (user['id'],))
        auth.end_all_sessions(user['id'])
        db.audit(None, 'password_reset', user['email'], email=user['email'])
