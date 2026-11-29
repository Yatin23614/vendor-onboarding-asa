"""Let an email sign in again after too many failed attempts.

    python -m scripts.unlock <email>      (from backend/; in Docker: docker compose exec app python -m scripts.unlock <email>)

Failed attempts before now stop counting. The sign-in history is kept, and the unlock is written
to the audit trail (actor "cli"). An admin setting a new password on the Users page also unlocks.
"""

import sys

from app import auth


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(__doc__)
        return 2
    email = auth.normalise_email(args[0])
    if not auth.unlock(email, actor="cli"):
        print(f"There is no account for {email}.")
        return 1
    print(f"Unlocked {email}. They can sign in again now.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
