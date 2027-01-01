"""Versioned identity storage. Normal requests can only open an existing database."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE users (
    id TEXT PRIMARY KEY NOT NULL,
    username TEXT UNIQUE NOT NULL COLLATE NOCASE,
    password_hash TEXT NOT NULL CHECK(password_hash LIKE '$argon2id$%'),
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    created_at INTEGER NOT NULL
);
CREATE TABLE tenants (
    id TEXT PRIMARY KEY NOT NULL,
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    created_at INTEGER NOT NULL
);
CREATE TABLE memberships (
    user_id TEXT NOT NULL REFERENCES users(id),
    tenant_id TEXT NOT NULL REFERENCES tenants(id),
    role TEXT NOT NULL CHECK(role IN ('owner','editor','viewer')),
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    PRIMARY KEY(user_id,tenant_id)
);
CREATE TABLE sessions (
    digest BLOB PRIMARY KEY NOT NULL CHECK(length(digest)=32),
    user_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    issued INTEGER NOT NULL,
    last_seen INTEGER NOT NULL,
    expires INTEGER NOT NULL CHECK(expires>issued),
    FOREIGN KEY(user_id,tenant_id) REFERENCES memberships(user_id,tenant_id) ON DELETE CASCADE
);
CREATE INDEX session_expiry ON sessions(expires);
CREATE TABLE attempts (
    bucket BLOB PRIMARY KEY NOT NULL,
    until_at INTEGER NOT NULL,
    hits INTEGER NOT NULL CHECK(hits>0)
);
CREATE INDEX attempt_expiry ON attempts(until_at);
PRAGMA user_version = 1;
COMMIT;
"""


class AuthRepository:
    def __init__(self, path: str):
        self.path = Path(path).resolve()

    def initialize(self, *, create: bool) -> None:
        if create and not self.path.exists():
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.path.touch(mode=0o600, exist_ok=False)
            with self.connection(check=False) as db:
                db.executescript(_SCHEMA)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            for table in ("users", "memberships", "tenants", "sessions", "attempts"):
                if not db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
                ).fetchone():
                    raise sqlite3.DatabaseError("Incomplete identity schema")

    @contextmanager
    def connection(
        self, *, check: bool = True, write: bool = False
    ) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=2)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            if check and db.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise sqlite3.DatabaseError("Unsupported identity schema")
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()
