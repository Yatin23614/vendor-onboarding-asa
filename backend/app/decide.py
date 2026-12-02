"""From check rows to a decision, and the two messages that go with it.

    any blocker failed  -> rejected
    any fixable failed  -> pending, waiting on the vendor (we tell them exactly what to send)
    any review          -> pending, waiting on a procurement reviewer (vendor is told we're checking)
    otherwise           -> approved

The vendor's message never says why a fraud or sanctions check failed: telling a bad actor which
check caught them helps them get past it next time. Procurement sees every reason.
"""

from app import site
from app.pet.guard import BANNED

# What a generic ask names when a check's own request could reveal an internal check (BANNED words). The key is
# the start of the check id; the first match wins.
_ASK_FIELDS = (("doc_present:", "the documents you sent"), ("doc_type:", "the documents you sent"),
               ("scan_quality:", "the documents you sent"), ("bank", "your bank details"),
               ("tax", "your tax ID"), ("pan", "your PAN"), ("gst", "your GSTIN and address"),
               ("company", "your company details"), ("lei", "your company details"),
               ("email", "your contact details"), ("phone", "your contact details"),
               ("insurance", "your insurance certificate"))
GENERIC_ASK = "Please check the details you sent."


def ask_text(check: dict) -> str:
    """What the vendor is asked, for one fixable row: its own request, unless those words could name an internal
    check (BANNED, Pip's list); then "Please check <field>". The email, the status page (portal.asks) and the
    decision's `requests` all use this one rule (final review M8)."""
    text = check.get("request") or ""
    if text and not BANNED.search(text):
        return text
    field = next((label for start, label in _ASK_FIELDS if check["id"].startswith(start)), "the details you sent")
    return f"Please check {field}."


def rejection_line() -> str:
    """The one sentence every rejection gets, whatever the reason (a duplicate too: saying "we already have
    these details" would tell anyone typing another company's tax ID that the company is registered)."""
    return f"Please contact the procurement team at {site.procurement_contact()} if you have questions."


def _no_end_stop(name: str) -> str:
    """A name that ends in a full stop ("Ltd.") put before the sentence's own full stop: one stop, not two."""
    return name[:-1] if name.endswith(".") else name


def decide(checks: list[dict]) -> dict:
    blockers = [c for c in checks if c["result"] == "failed" and c["severity"] == "blocker"]
    fixable, seen = [], set()
    for c in checks:
        if c["result"] == "failed" and c["severity"] == "fixable" and c.get("group", c["id"]) not in seen:
            seen.add(c.get("group", c["id"]))
            fixable.append(c)
    review = [c for c in checks if c["result"] == "review"]
    warnings = [c for c in checks if c["result"] == "warning"]
    passed = [c for c in checks if c["result"] == "passed"]

    if blockers:
        status, kind = "rejected", None
        headline = blockers[0]["reason"]
    elif fixable:
        status, kind = "pending", "vendor_action"
        headline = f"The vendor needs to fix or send {_items(len(fixable))}."
    elif review:
        status, kind = "pending", "internal_review"
        headline = f"A procurement reviewer must check {_items(len(review))} before approval."
    else:
        status, kind = "approved", None
        headline = f"All {len(passed)} checks passed."

    return {
        "status": status,
        "pending_kind": kind,
        "headline": headline,
        "counts": {"passed": len(passed), "blockers": len(blockers), "fixable": len(fixable),
                   "review": len(review), "warnings": len(warnings)},
        "blockers": [_brief(c) for c in blockers],
        "requests": [ask_text(c) for c in fixable],
        "review_items": [_brief(c) for c in review],
        "warnings": [_brief(c) for c in warnings],
    }


def _items(n: int) -> str:
    return "1 thing" if n == 1 else f"{n} things"


def _brief(check: dict) -> dict:
    return {"id": check["id"], "title": check["title"], "reason": check["reason"]}


def vendor_message(decision: dict, sub: dict, run_id: str, vendor_id: str | None) -> dict | None:
    contact = (sub.get("contact") or {})
    email = contact.get("email")
    if not email or "@" not in email:
        return None
    name = contact.get("name") or "there"
    company = (sub.get("company") or {}).get("legal_name") or "your company"
    company_ = _no_end_stop(company)  # where a sentence ends right after the name
    status = decision["status"]

    if status == "approved":
        subject = f"You're set up as a vendor ({vendor_id})"
        body = (f"Hi {name},\n\n{company} is now an approved vendor. Your vendor ID is {vendor_id}; please put it "
                "on every invoice so we can match and pay it quickly.\n\nPayments will go to the bank account you "
                "confirmed. If it ever changes, we will verify the change by phone before paying into a new "
                "account.\n\nProcurement team")
    elif decision["pending_kind"] == "vendor_action":
        # A last guard for a decision made elsewhere: no line with a BANNED word reaches the vendor's inbox.
        asked = [r if r and not BANNED.search(r) else GENERIC_ASK for r in decision["requests"]]
        items = "\n".join(f"{i}. {r}" for i, r in enumerate(asked, 1))
        n = len(decision["requests"])
        subject = f"Action needed: {'1 item' if n == 1 else f'{n} items'} to complete your vendor registration"
        body = (f"Hi {name},\n\nThanks for registering {company_}. Before we can approve it we need the "
                f"following:\n\n{items}\n\nYou can upload these and correct your details here: "
                f"{site.portal_run_url(run_id)}\nEverything else you sent is fine; you don't need to send it again.\n\n"
                "Procurement team")
    elif status == "pending":
        subject = "We're reviewing your vendor registration"
        body = (f"Hi {name},\n\nThanks for registering {company_}. Your details are complete; our team is "
                "checking a few of them and will get back to you within 2 working days. There's nothing you "
                "need to do right now.\n\nProcurement team")
    else:
        # The same words whatever the reason: never which check failed.
        subject = "Your vendor registration"
        body = f"Hi {name},\n\nWe couldn't accept the registration for {company_}. {rejection_line()}\n\nProcurement team"
    return {"to": email, "subject": subject, "body": body}
