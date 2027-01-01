"""Authorize before FastAPI reads multipart bodies or resolves service dependencies."""

import re
import sqlite3

from starlette.concurrency import run_in_threadpool
from starlette.formparsers import MultiPartException
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.runtime import admit, busy
from app.services.auth_service import AuthError, AuthService

PUBLIC = {("GET", "/ready"), ("GET", "/health"), ("POST", "/auth/login"), ("POST", "/user")}
OPERATIONS = {
    ("GET", "/auth/me"): "session",
    ("GET", "/documents"): "query",
    ("DELETE", "/documents"): "delete",
    ("POST", "/query"): "query",
    ("POST", "/upload-doc"): "upload",
    ("GET", "/logs"): "logs",
    ("GET", "/analytics"): "logs",
    ("GET", "/analytics/export"): "logs",
    ("GET", "/analytics/metrics"): "logs",
    ("GET", "/analytics/evaluations"): "logs",
    ("POST", "/auth/logout"): "logout",
}
ERRORS = {
    401: ("UNAUTHORIZED", "Authentication required or invalid credentials."),
    403: ("FORBIDDEN", "Access denied."),
    409: ("CONFLICT", "Registration unavailable."),
    413: ("PAYLOAD_TOO_LARGE", "Request exceeds the allowed size."),
    422: ("INVALID_INPUT", "Invalid request."),
    429: ("RATE_LIMITED", "Try again later."),
    503: ("AUTH_UNAVAILABLE", "Authentication unavailable."),
}


def auth_failure(status: int) -> JSONResponse:
    code, message = ERRORS[status]
    headers = {"Cache-Control": "no-store"}
    if status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(
        {"error_code": code, "message": message}, status_code=status, headers=headers
    )


class UploadLengthMiddleware:
    """Check the stream before multipart parsing, inside the authentication gate."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        expected = scope.get("state", {}).get("upload_length")
        if expected is None:
            await self.app(scope, receive, send)
            return
        remaining = expected

        async def bounded() -> Message:
            nonlocal remaining
            message = await receive()
            if message["type"] == "http.request":
                remaining -= len(message.get("body", b""))
                if remaining < 0 or (not message.get("more_body", False) and remaining):
                    # Starlette closes any partially spooled files on this exception.
                    raise MultiPartException("Invalid upload length")
            return message

        await self.app(scope, bounded, send)


class TenantContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        auth: AuthService = request.app.state.auth
        route = request.method, request.scope["path"]
        if request.method == "GET" and re.fullmatch(
            r"/workspace/(?:assets/[A-Za-z0-9_-]+\.(?:js|css))?", route[1]
        ):
            page = await call_next(request)
            page.headers["Content-Security-Policy"] = (
                "default-src 'self'; object-src 'none'; base-uri 'none'; "
                "frame-ancestors 'none'; form-action 'none'"
            )
            page.headers["X-Content-Type-Options"] = "nosniff"
            page.headers["Referrer-Policy"] = "no-referrer"
            return page
        if route in PUBLIC or (
            auth.settings.APP_ENV == "development"
            and route[0] == "GET"
            and route[1] in {"/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}
        ):
            if route == ("POST", "/user") and not auth.settings.AUTH_REGISTRATION_ENABLED:
                return auth_failure(403)
            if request.method == "POST":
                # Both public POST routes accept small JSON credentials only.
                sizes = request.headers.getlist("content-length")
                if (
                    len(sizes) != 1
                    or "transfer-encoding" in request.headers
                    or not re.fullmatch(r"[0-9]{1,4}", sizes[0])
                    or int(sizes[0]) > 8192
                ):
                    return auth_failure(413)
            public_response = await call_next(request)
            if request.method == "POST":
                public_response.headers["Cache-Control"] = "no-store"
            return public_response
        values = request.headers.getlist("authorization")
        match = (
            re.fullmatch(r"Bearer ([A-Za-z0-9_-]{43})", values[0], flags=re.I | re.ASCII)
            if len(values) == 1
            else None
        )
        if not match:
            return auth_failure(401)
        if (
            "x-user-id" in request.headers
            or "x-tenant-id" in request.headers
            or any(k in request.query_params for k in ("tenant_id", "user_id", "role"))
        ):
            return auth_failure(403)
        operation = OPERATIONS.get(route)
        if not operation:
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        try:
            ctx = await run_in_threadpool(auth.authorize, match[1], operation)
        except AuthError as exc:
            return auth_failure(exc.status)
        except sqlite3.Error:
            return auth_failure(503)
        request.state.auth = ctx
        if not admit(request.scope, ctx.tenant_id):
            return busy(429)
        if route == ("POST", "/query"):
            sizes = request.headers.getlist("content-length")
            if (
                len(sizes) != 1
                or "transfer-encoding" in request.headers
                or not re.fullmatch(r"[0-9]{1,6}", sizes[0])
                or int(sizes[0]) > 65536
            ):
                return auth_failure(413)
        if operation == "upload":
            # Bound multipart parsing and spooling before FastAPI reads the body.
            sizes = request.headers.getlist("content-length")
            maximum = auth.settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024 + 65536
            if (
                len(sizes) != 1
                or "transfer-encoding" in request.headers
                or not re.fullmatch(r"[0-9]{1,12}", sizes[0])
                or int(sizes[0]) > maximum
            ):
                return auth_failure(413)
            # Do not let URL-encoded bodies bypass multipart part limits.
            media = request.headers.getlist("content-type")
            if (
                len(media) != 1
                or media[0].partition(";")[0].strip().lower() != "multipart/form-data"
            ):
                return auth_failure(422)
            request.state.upload_length = int(sizes[0])
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response
