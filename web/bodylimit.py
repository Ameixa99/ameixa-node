"""Request body size limit (413 once the limit is passed, with or without Content-Length)."""

import json
from typing import Optional


class _TooLarge(Exception):
    pass


class BodySizeLimitMiddleware:
    METHODS = {"POST", "PUT", "PATCH", "DELETE"}

    def __init__(self, app, default: int = 16 * 1024, limits: Optional[dict] = None):
        self.app = app
        self.default = default
        self.limits = limits or {}

    async def _reject(self, send, status=413, msg="request body too large"):
        body = json.dumps({"error": msg}).encode()
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"connection", b"close"),
            ],
        })
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method", "GET") not in self.METHODS:
            return await self.app(scope, receive, send)

        max_bytes = self.limits.get(scope.get("path", ""), self.default)

        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        cl = headers.get(b"content-length")
        if cl is not None:
            try:
                declared = int(cl)
            except ValueError:
                return await self._reject(send, 400, "invalid content-length")
            if declared < 0:
                return await self._reject(send, 400, "invalid content-length")
            if declared > max_bytes:
                return await self._reject(send)

        received = 0
        started = False

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > max_bytes:
                    raise _TooLarge()
            return message

        async def tracking_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except _TooLarge:
            if not started:
                await self._reject(send)
