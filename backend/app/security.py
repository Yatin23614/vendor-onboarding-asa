"""Security headers on every response.

A pure ASGI middleware: it edits the headers in the `http.response.start` message and passes the body
through untouched, so the live run stream (text/event-stream) is never buffered."""

import logging
import os

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse

log = logging.getLogger(__name__)

# style-src is 'self' only (security L3): the stylesheet is a file, index.html has no <style> or style attribute, and
# the few styles React sets (style={{...}}) go through the CSSOM, which CSP does not block. A <style> tag or a
# style="..." attribute in served HTML would be refused; test_web_delivery checks the built index.html for both.
CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self'; "
       "frame-ancestors 'none'; base-uri 'self'; form-action 'self'")

PERMISSIONS_POLICY = ("camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=(), "
                      "browsing-topics=()")


class SecurityHeaders:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False
        is_api = scope["path"].startswith("/api/")

        async def send_with_headers(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                message.setdefault("headers", [])
                headers = MutableHeaders(scope=message)
                headers["Content-Security-Policy"] = CSP
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "same-origin"
                headers["X-Frame-Options"] = "DENY"
                # No camera, microphone, location or payment APIs for this site or anything it embeds, and no
                # shared browsing context with a window that opened it (security L3).
                headers["Permissions-Policy"] = PERMISSIONS_POLICY
                headers["Cross-Origin-Opener-Policy"] = "same-origin"
                if os.environ.get("VO_COOKIE_SECURE") != "0":  # read per response: plain http has no HSTS
                    headers["Strict-Transport-Security"] = "max-age=31536000"
                if is_api:  # answers carry personal data; no-store wins over any route's own setting
                    headers["Cache-Control"] = "no-store"
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            # Starlette's own 500 handler sits outside every middleware, so its answer would carry no
            # security headers. Answer here instead, with nothing about the error in the body.
            if started:
                raise
            log.exception("Unhandled error on %s", scope["path"])
            await JSONResponse({"detail": "Something went wrong"}, status_code=500)(scope, receive, send_with_headers)
