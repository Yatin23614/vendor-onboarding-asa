"""Create or update the database schema, as the owner role (production Postgres).

    VO_DB_URL=postgresql://vo_owner:...@host/vo ../.venv/bin/python -m scripts.migrate

Then grant the app's role only what it needs (deploy/postgres-roles.sql) and start the app with
VO_DB_MIGRATE=0 and its own VO_DB_URL. The app can then add audit lines but never change them,
even if it is compromised. SQLite (the demo) needs none of this.
"""

from app import db


def main():
    db.conn()
    print(f"Schema ready ({db.dialect()}).")


if __name__ == "__main__":
    main()
