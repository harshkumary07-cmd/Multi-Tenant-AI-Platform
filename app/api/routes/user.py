"""Account registration and opaque session endpoints."""

import sqlite3
from datetime import UTC, datetime

from argon2.exceptions import Argon2Error, InvalidHashError
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.config.dependencies import get_current_user_id
from app.middleware.tenant_context import auth_failure
from app.services.auth_service import USERNAME, AuthError, AuthService

router = APIRouter()


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    user_id: str = Field(min_length=1, max_length=64, pattern=f"^{USERNAME}$")
    password: SecretStr = Field(min_length=15, max_length=128)


class UserCreateResponse(BaseModel):
    user_id: str
    created_at: datetime
    message: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    tenant_id: str


def peer(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/user", response_model=UserCreateResponse, status_code=201)
def create_user(request: Request, body: Credentials) -> UserCreateResponse | JSONResponse:
    auth: AuthService = request.app.state.auth
    try:
        auth.throttle(peer(request), body.user_id, "register")
        auth.provision(body.user_id, body.password.get_secret_value())
    except AuthError as exc:
        return auth_failure(exc.status)
    except (sqlite3.Error, Argon2Error, InvalidHashError):
        return auth_failure(503)
    return UserCreateResponse(
        user_id=body.user_id,
        created_at=datetime.now(UTC),
        message="Account created. Sign in at /auth/login.",
    )


@router.post("/auth/login", response_model=LoginResponse)
def login(request: Request, response: Response, body: Credentials) -> LoginResponse | JSONResponse:
    auth: AuthService = request.app.state.auth
    try:
        token, tenant = auth.login(body.user_id, body.password.get_secret_value(), peer(request))
    except AuthError as exc:
        return auth_failure(exc.status)
    except (sqlite3.Error, Argon2Error, InvalidHashError):
        return auth_failure(503)
    response.headers["Cache-Control"] = "no-store"
    return LoginResponse(
        access_token=token, tenant_id=tenant, expires_in=auth.settings.AUTH_SESSION_TTL_SECONDS
    )


@router.post("/auth/logout", status_code=204, dependencies=[Depends(get_current_user_id)])
def logout() -> Response:
    """The middleware atomically checks and revokes this session."""
    return Response(status_code=204)
