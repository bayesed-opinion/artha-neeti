"""Request checks shared by the public endpoints: who is calling, whether they
are the owner, and how large a request body may grow."""

from __future__ import annotations

import os
import secrets

from fastapi import HTTPException, Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

TOO_LARGE = "The file is over the {limit:.0f} MB limit."


def client_address(request: Request, *, proxies: int, header: str = "") -> str:
    """The caller's address, as reported by the hosting proxy.

    A visitor can send any X-Forwarded-For they like and each proxy appends to
    it, so only the last `proxies` entries can be trusted: the address is the
    entry that many places from the right. `header` names a header the platform
    always sets itself (Cloudflare's CF-Connecting-IP), which wins when present.
    """
    headers = getattr(request, "headers", None) or {}
    if header and headers.get(header):
        return headers[header].strip()
    if proxies > 0:
        raw = headers.getlist("x-forwarded-for") if hasattr(headers, "getlist") else []
        entries = [e.strip() for e in ",".join(raw).split(",") if e.strip()]
        if len(entries) >= proxies:
            return entries[-proxies]
    return request.client.host if request.client else "unknown"


def is_admin(token: str | None) -> bool:
    """Whether `token` matches ADMIN_TOKEN. Always false while that is unset."""
    expected = os.environ.get("ADMIN_TOKEN", "")
    if not expected or not token:
        return False
    return secrets.compare_digest(token.encode(), expected.encode())


class BodyLimit:
    """Stops reading a request to `path` once its body passes `max_bytes()`.

    The form parser writes the whole body to a temporary file before the
    endpoint runs, so the limit has to apply while the body arrives.
    """

    # Room for the multipart boundaries and the other form fields.
    OVERHEAD = 64 * 1024

    def __init__(self, app: ASGIApp, *, path: str, max_bytes) -> None:
        self.app = app
        self.path = path
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] != self.path:
            await self.app(scope, receive, send)
            return

        limit = self.max_bytes()
        declared = next((v for k, v in scope["headers"] if k == b"content-length"), b"0")
        received = int(declared) if declared.isdigit() else 0
        too_large = received > limit + self.OVERHEAD
        received = 0

        async def limited() -> Message:
            nonlocal received
            if too_large:
                raise HTTPException(413, TOO_LARGE.format(limit=limit / 2**20))
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit + self.OVERHEAD:
                raise HTTPException(413, TOO_LARGE.format(limit=limit / 2**20))
            return message

        await self.app(scope, limited, send)
