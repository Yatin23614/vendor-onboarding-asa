"""A size bound on every request body, checked before the body is read.

A pure ASGI middleware, so nothing is buffered here. On an upload route (`UPLOAD_PATHS`) a form (multipart or url-encoded) is refused with 413
when its Content-Length is missing or above that route's limit: room for every document slot plus 1 MB of other
fields on the onboarding forms, and one bank letter plus 1 MB on a bank-change request or a live document check.
Any other body, and any body on another route, is refused above 64 KB: at once when its Content-Length says so, or, when it is sent
without one, as soon as the bytes that arrive pass the limit. The bytes are counted in both cases, in case
the header lied. (Pip's routes keep their own, smaller 32 KB cap.)"""

import re

from starlette.responses import JSONResponse

from app.schema import DOC_LABELS

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_FORM_BYTES = len(DOC_LABELS) * MAX_FILE_BYTES + 1024 * 1024
ONE_LETTER_BYTES = MAX_FILE_BYTES + 1024 * 1024  # a bank-change request: one bank letter and the bank fields
MAX_JSON_BYTES = 64 * 1024
TOO_LARGE = "This upload is too large."
REQUEST_TOO_LARGE = "This request is too large."
FORM_TYPES = (b"multipart/form-data", b"application/x-www-form-urlencoded")
# The only routes that take documents, each with its own limit. Every other route gets the 64 KB limit,
# whatever its Content-Type says.
# A limit is named, not copied, so it is read when a request comes in.
UPLOAD_LIMITS = tuple((re.compile(p), limit) for p, limit in (
    (r"^/api/runs/?$", "MAX_FORM_BYTES"),
    (r"^/api/runs/[^/]+/resubmit/?$", "MAX_FORM_BYTES"),
    (r"^/api/portal/runs/?$", "MAX_FORM_BYTES"),
    (r"^/api/portal/runs/[^/]+/resubmit/?$", "MAX_FORM_BYTES"),
    (r"^/api/portal/bank-changes/?$", "ONE_LETTER_BYTES"),
    (r"^/api/portal/documents/check/?$", "ONE_LETTER_BYTES"),  # the live check: one file and the slot name
))
UPLOAD_PATHS = tuple(p for p, _ in UPLOAD_LIMITS)


def limit_for(path: str) -> int | None:
    """The form limit of an upload route, or None for any other path."""
    return next((globals()[name] for p, name in UPLOAD_LIMITS if p.match(path)), None)


def is_upload_path(path: str) -> bool:
    return limit_for(path) is not None


class _TooLarge(Exception):
    pass


class UploadGuard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "PATCH"):
            await self.app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        kind = headers.get(b"content-type", b"").lower()
        length = headers.get(b"content-length")
        form_limit = limit_for(scope.get("path", "")) if kind.startswith(FORM_TYPES) else None
        if form_limit is not None:
            limit, words = form_limit, TOO_LARGE
            refuse = length is None or not length.isdigit() or int(length) > limit
        else:
            limit, words = MAX_JSON_BYTES, REQUEST_TOO_LARGE
            refuse = length is not None and (not length.isdigit() or int(length) > limit)
        if refuse:
            await JSONResponse({"detail": words}, status_code=413)(scope, receive, send)
            return

        seen = 0
        started = False

        async def counting_receive():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    raise _TooLarge()
            return message

        async def tracking_send(message):
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, counting_receive, tracking_send)
        except _TooLarge:
            if started:
                raise
            await JSONResponse({"detail": words}, status_code=413)(scope, receive, send)
