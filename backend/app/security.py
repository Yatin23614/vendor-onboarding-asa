"""Security headers on every response.

A pure ASGI middleware: it edits the headers in the `http.response.start` message and passes the body
through untouched, so the live run stream (text/event-stream) is never buffered."""

import os

from starlette.datastructures import MutableHeaders

CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
       "frame-ancestors 'none'; base-uri 'self'; form-action 'self'")


class SecurityHeaders:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_api = scope["path"].startswith("/api/")

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Content-Security-Policy"] = CSP
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "same-origin"
                headers["X-Frame-Options"] = "DENY"
                if os.environ.get("VO_COOKIE_SECURE") != "0":  # read per response: plain http has no HSTS
                    headers["Strict-Transport-Security"] = "max-age=31536000"
                if is_api:  # answers carry personal data; no-store wins over any route's own setting
                    headers["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, send_with_headers)
