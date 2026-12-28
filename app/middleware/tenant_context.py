"""Authorize before FastAPI reads multipart bodies or resolves service dependencies."""

import re
import sqlite3

from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.services.auth_service import AuthError, AuthService

PUBLIC = {("GET", "/health"), ("POST", "/auth/login"), ("POST", "/user")}
OPERATIONS = {
    ("POST", "/query"): "query",
    ("POST", "/upload-doc"): "upload",
    ("GET", "/logs"): "logs",
    ("POST", "/auth/logout"): "logout",
}
ERRORS = {
    401: ("UNAUTHORIZED", "Authentication required or invalid credentials."),
    403: ("FORBIDDEN", "Access denied."),
    409: ("CONFLICT", "Registration unavailable."),
    413: ("PAYLOAD_TOO_LARGE", "Credential request exceeds the allowed size."),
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


class TenantContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        auth: AuthService = request.app.state.auth
        route = request.method, request.scope["path"]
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
            return await call_next(request)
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
        return await call_next(request)
