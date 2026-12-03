"""Read the latest local password-reset message for one account (server operator only).

docker compose exec app python -m scripts.read_reset_mail your@email.example
Never exposed through the website. Local messages contain short-lived bearer credentials.
"""

import sys
from email import policy
from email.parser import Parser

from app import auth, db


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    email = auth.normalise_email(sys.argv[1])
    folder = db.VAR / 'password-reset-mail'
    for path in sorted(folder.glob('*.eml'), key=lambda p: p.stat().st_mtime_ns, reverse=True):
        if path.stat().st_mtime < auth._now().timestamp() - 30 * 60:
            continue
        message = Parser(policy=policy.default).parsestr(path.read_text(encoding='utf-8'))
        if auth.normalise_email(str(message['To'])) == email:
            print(message.get_content())
            return 0
    print('No local reset message for that email. Request a new link, or check SMTP delivery settings.')
    return 1


if __name__ == '__main__':
    sys.exit(main())
