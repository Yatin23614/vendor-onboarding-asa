"""A size bound on every submitted form, checked before the body is read.

A pure ASGI middleware, so nothing is buffered here. A form (multipart or url-encoded) is refused with 413
when its Content-Length is missing or above the room for every document slot plus 1 MB of other fields,
and the bytes that actually arrive are counted too, in case the header lied."""

from starlette.responses import JSONResponse

from app.schema import DOC_LABELS

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_FORM_BYTES = len(DOC_LABELS) * MAX_FILE_BYTES + 1024 * 1024
TOO_LARGE = "This upload is too large."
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
        if not kind.startswith(FORM_TYPES):
            await self.app(scope, receive, send)
            return
        length = headers.get(b"content-length")
        if length is None or not length.isdigit() or int(length) > MAX_FORM_BYTES:
            await JSONResponse({"detail": TOO_LARGE}, status_code=413)(scope, receive, send)
            return

        seen = 0
        started = False

        async def counting_receive():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > MAX_FORM_BYTES:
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
            await JSONResponse({"detail": TOO_LARGE}, status_code=413)(scope, receive, send)
