"""Single-worker admission leases last through worker completion and telemetry flush."""

import asyncio
import time
from collections import Counter
from contextvars import ContextVar
from threading import Lock

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.models.exceptions import LLMTimeoutError

deadline: ContextVar[float | None] = ContextVar("deadline", default=None)


def remaining(limit: float) -> float:
    end = deadline.get()
    if limit <= 0:
        raise LLMTimeoutError("Processing deadline")
    if end is None:
        return limit
    left = end - time.monotonic()
    if left <= 0:
        raise LLMTimeoutError("Processing deadline")
    return min(limit, left)


class Pool:
    def __init__(self) -> None:
        self.lock = Lock()
        self.active: Counter[str] = Counter()

    def take(self, leases: list[str], key: str, cap: int) -> bool:
        with self.lock:
            if self.active[key] >= cap:
                return False
            self.active[key] += 1
            leases.append(key)
            return True

    def release(self, leases: list[str]) -> None:
        with self.lock:
            for k in leases:
                self.active[k] -= 1
                if not self.active[k]:
                    del self.active[k]


def busy(status: int) -> JSONResponse:
    return JSONResponse(
        {"detail": "Capacity temporarily unavailable"},
        status_code=status,
        headers={"Retry-After": "2", "Cache-Control": "no-store"},
    )


def admit(scope: Scope, tenant: str) -> bool:
    if "atlas_pool" not in scope:
        return True
    pool: Pool = scope["atlas_pool"]
    leases = scope["atlas_leases"]
    path = scope["path"]
    if not pool.take(leases, "tenant:" + tenant, 4):
        return False
    if path == "/upload-doc" or scope["method"] == "DELETE":
        if not pool.take(leases, "mutation:" + tenant, 1):
            return False
    return True


class Admission:
    def __init__(self, app: ASGIApp):
        self.app = app
        self.pool = Pool()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] == "/health":
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        leases: list[str] = []
        token = deadline.set(time.monotonic() + (120 if path == "/upload-doc" else 60))
        try:
            scope["atlas_pool"] = self.pool
            scope["atlas_leases"] = leases
            gate, cap = (
                ("auth", 8)
                if path in ("/auth/login", "/user")
                else (
                    ("upload", 2)
                    if path == "/upload-doc"
                    else ("report", 3)
                    if path.startswith("/analytics") or path == "/logs"
                    else ("query", 8)
                    if path == "/query"
                    else ("misc", 12)
                )
            )
            if not self.pool.take(leases, "all", 20) or not self.pool.take(leases, gate, cap):
                await busy(503)(scope, receive, send)
                return
            body_done = False

            async def bounded() -> Message:
                nonlocal body_done
                if body_done:
                    return await receive()
                try:
                    message = await asyncio.wait_for(receive(), remaining(125))
                    body_done = not message.get("more_body", False)
                    return message
                except TimeoutError:
                    raise LLMTimeoutError("Body deadline") from None

            await self.app(scope, bounded, send)
        finally:
            self.pool.release(leases)
            deadline.reset(token)
