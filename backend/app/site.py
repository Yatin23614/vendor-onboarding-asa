"""Where the site lives and who vendors can contact, from settings (environment variables).

VO_PUBLIC_URL: the address vendors open, used for links in vendor messages (default http://localhost:8000).
VO_PROCUREMENT_CONTACT: the procurement team's email address shown to vendors (default procurement@example.test).
Read on every use, so a change needs only a restart."""

import os

DEFAULT_PUBLIC_URL = "http://localhost:8000"
DEFAULT_CONTACT = "procurement@example.test"


def public_url() -> str:
    return (os.environ.get("VO_PUBLIC_URL") or DEFAULT_PUBLIC_URL).strip().rstrip("/")


def procurement_contact() -> str:
    return (os.environ.get("VO_PROCUREMENT_CONTACT") or DEFAULT_CONTACT).strip()


def portal_run_url(run_id: str) -> str:
    return f"{public_url()}/portal/runs/{run_id}"
