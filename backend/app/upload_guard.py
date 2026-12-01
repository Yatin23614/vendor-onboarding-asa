"""A size bound on every request body, checked before the body is read.

A pure ASGI middleware, so nothing is buffered here. A form (multipart or url-encoded) is refused with 413
when its Content-Length is missing or above the room for every document slot plus 1 MB of other fields.
Any other body (JSON) is refused above 64 KB: at once when its Content-Length says so, or, when it is sent
without one, as soon as the bytes that arrive pass the limit. The bytes are counted in both cases, in case
the header lied. (Pip's routes keep their own, smaller 32 KB cap.)"""

from starlette.responses import JSONResponse

from app.schema import DOC_LABELS

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_FORM_BYTES = len(DOC_LABELS) * MAX_FILE_BYTES + 1024 * 1024
MAX_JSON_BYTES = 64 * 1024
TOO_LARGE = "This upload is too large."
REQUEST_TOO_LARGE = "This request is too large."
FORM_TYPES = (b"multipart/form-data", b"application/x-www-form-urlencoded")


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
        if kind.startswith(FORM_TYPES):
            limit, words = MAX_FORM_BYTES, TOO_LARGE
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
