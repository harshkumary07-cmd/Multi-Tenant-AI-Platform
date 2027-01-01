"""Account provisioning and per-request authorization for one tenant per session."""

import hashlib
import re
import secrets
import time
from dataclasses import dataclass
from threading import BoundedSemaphore
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from argon2.low_level import Type

from app.config.settings import Settings
from app.repositories.auth_repository import AuthRepository

HASHER = PasswordHasher(time_cost=2, memory_cost=32768, parallelism=1, type=Type.ID)
_HASH_SLOTS = BoundedSemaphore(2)
USERNAME = r"[A-Za-z0-9_-]{1,64}"
ROLES = frozenset({"owner", "editor", "viewer"})


@dataclass(frozen=True)
class AuthContext:
    user_id: str
    tenant_id: str
    role: str

    def require(self, operation: str) -> None:
        permissions = {
            "query": ROLES,
            "session": ROLES,
            "upload": {"owner", "editor"},
            "logs": {"owner"},
            "delete": {"owner"},
            "logout": ROLES,
        }
        if self.role not in permissions.get(operation, ()):
            raise AuthError(403)


class AuthError(Exception):
    def __init__(self, status: int):
        super().__init__(status)
        self.status = status


def digest(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()


def password_work(password: str, encoded: str | None = None) -> str:
    if not 15 <= len(password) <= 128 or len(password.encode()) > 512:
        raise AuthError(422)
    if not _HASH_SLOTS.acquire(blocking=False):
        raise AuthError(503)
    try:
        if encoded is None:
            return HASHER.hash(password)
        try:
            HASHER.verify(encoded, password)
        except VerifyMismatchError:
            raise AuthError(401) from None
        return HASHER.hash(password) if HASHER.check_needs_rehash(encoded) else encoded
    finally:
        _HASH_SLOTS.release()


class AuthService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.repo = AuthRepository(settings.AUTH_DATABASE_PATH)
        self.dummy = password_work(secrets.token_urlsafe(32))

    def throttle(self, peer: str, username: str, operation: str) -> None:
        """Reserve attempts before expensive work, even across concurrent requests."""
        limit = self.settings.AUTH_LOGIN_RATE_LIMIT
        with self.repo.connection(write=True) as db:
            now = int(time.time())
            db.execute("DELETE FROM attempts WHERE until_at<=?", (now,))
            for scope, key, maximum in (
                ("peer", peer, limit * 10),
                ("account", username.lower(), limit),
            ):
                bucket = digest(f"{operation}:{scope}:{key}")
                result = db.execute(
                    """INSERT INTO attempts VALUES(?,?,1)
                    ON CONFLICT(bucket) DO UPDATE SET hits=hits+1 WHERE hits<?""",
                    (bucket, now + self.settings.AUTH_LOGIN_WINDOW_SECONDS, maximum),
                )
                if not result.rowcount:
                    raise AuthError(429)

    def provision(self, username: str, password: str) -> AuthContext:
        if not re.fullmatch(USERNAME, username):
            raise AuthError(422)
        encoded = password_work(password)
        ctx = AuthContext("usr_" + uuid4().hex, "tnt_" + uuid4().hex, "owner")
        now = int(time.time())
        with self.repo.connection(write=True) as db:
            created = db.execute(
                """INSERT INTO users(id,username,password_hash,created_at)
                         VALUES(?,?,?,?) ON CONFLICT(username) DO NOTHING""",
                (ctx.user_id, username, encoded, now),
            )
            if not created.rowcount:
                raise AuthError(409)
            db.execute("INSERT INTO tenants(id,created_at) VALUES(?,?)", (ctx.tenant_id, now))
            db.execute(
                "INSERT INTO memberships(user_id,tenant_id,role) VALUES(?,?,?)",
                (ctx.user_id, ctx.tenant_id, ctx.role),
            )
        return ctx

    def login(self, username: str, password: str, peer: str) -> tuple[str, str]:
        self.throttle(peer, username, "login")
        with self.repo.connection() as db:
            user = db.execute(
                "SELECT id,password_hash FROM users WHERE username=?", (username,)
            ).fetchone()
        previous = user["password_hash"] if user else self.dummy
        replacement = password_work(password, previous)
        if not user:
            raise AuthError(401)
        token = secrets.token_urlsafe(32)
        with self.repo.connection(write=True) as db:
            # Resolve membership again after hashing, under the session write lock.
            rows = db.execute(
                """SELECT t.id FROM memberships m JOIN tenants t ON t.id=m.tenant_id
                JOIN users u ON u.id=m.user_id WHERE u.id=? AND u.password_hash=?
                AND u.active=1 AND t.active=1 AND m.active=1""",
                (user["id"], previous),
            ).fetchall()
            if len(rows) != 1:
                raise AuthError(401)
            tenant = str(rows[0]["id"])
            if replacement != previous:
                db.execute("UPDATE users SET password_hash=? WHERE id=?", (replacement, user["id"]))
            now = int(time.time())
            db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
            db.execute(
                "INSERT INTO sessions VALUES(?,?,?,?,?,?)",
                (
                    digest(token),
                    user["id"],
                    tenant,
                    now,
                    now,
                    now + self.settings.AUTH_SESSION_TTL_SECONDS,
                ),
            )
        return token, tenant

    def authorize(self, token: str, operation: str) -> AuthContext:
        key = digest(token)
        with self.repo.connection(write=True) as db:
            now = int(time.time())
            row = db.execute(
                """SELECT s.user_id,s.tenant_id,m.role,m.active AS member,t.active AS tenant
                FROM sessions s JOIN users u ON u.id=s.user_id JOIN tenants t ON t.id=s.tenant_id
                JOIN memberships m ON m.user_id=s.user_id AND m.tenant_id=s.tenant_id
                WHERE s.digest=? AND u.active=1 AND s.expires>? AND s.last_seen>?""",
                (key, now, now - self.settings.AUTH_IDLE_TIMEOUT_SECONDS),
            ).fetchone()
            if not row:
                raise AuthError(401)
            if not row["member"] or not row["tenant"]:
                raise AuthError(403)
            ctx = AuthContext(row["user_id"], row["tenant_id"], row["role"])
            ctx.require(operation)
            if operation == "logout":
                db.execute("DELETE FROM sessions WHERE digest=?", (key,))
            elif operation != "session":
                db.execute("UPDATE sessions SET last_seen=? WHERE digest=?", (now, key))
        return ctx
