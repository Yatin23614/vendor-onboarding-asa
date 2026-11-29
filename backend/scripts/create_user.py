"""Create an account. The password is asked for twice and never shown.

    python -m scripts.create_user <email> <name> <role>      (from backend/; role: viewer | reviewer | admin)
"""

import getpass
import sys

from app import auth


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 3:
        print(__doc__)
        return 2
    email, name, role = args
    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Password again: "):
        print("The two passwords are not the same.")
        return 1
    try:
        user = auth.create_user(email, name, role, password, actor="cli")
    except auth.AuthError as error:
        print(error)
        return 1
    print(f"Created {user['role']} {user['email']}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
