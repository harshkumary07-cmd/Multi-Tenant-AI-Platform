"""Atomic UTC-day reservations. Unconfirmed execution always consumes its full bound."""

import sqlite3
import time
from contextlib import closing
from datetime import date
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from uuid import uuid4

from app.config.settings import Settings, TenantInference
from app.services.managed_provider import InferenceError


def micros(s: Settings, p: TenantInference, prompt: int, output: int) -> int:
    rate = s.PRICES_USD.get(p.deployment)
    if not rate or rate.effective > date.today() or min(prompt, output) < 0:
        raise InferenceError("forbidden")
    total = (
        Decimal(str(rate.input_per_million)) * prompt
        + Decimal(str(rate.output_per_million)) * output
    )
    if total > 10**12:
        raise InferenceError("forbidden")
    return int(total.to_integral_value(rounding=ROUND_CEILING))


class Ledger:
    def __init__(self, s: Settings):
        self.s = s
        self.uri = Path(s.AUTH_DATABASE_PATH).resolve().as_uri() + "?mode=rw"

    def connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.uri, uri=True, timeout=0.4)

    def initialize(self) -> None:
        with closing(self.connect()) as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS inference_usage(
              id TEXT PRIMARY KEY, tenant TEXT NOT NULL, day INTEGER NOT NULL,
              deployment TEXT NOT NULL, reserved INTEGER NOT NULL CHECK(reserved>=0),
              charged INTEGER CHECK(charged BETWEEN 0 AND reserved));
            CREATE INDEX IF NOT EXISTS usage_window ON inference_usage(tenant,day);
            CREATE INDEX IF NOT EXISTS usage_age ON inference_usage(day);
            """)

    def reserve(self, tenant: str, p: TenantInference) -> str:
        bound = 0
        if not p.deployment.startswith("ollama/"):
            context = self.s.CLOUD_CONTEXTS.get(p.deployment, 0)
            if (
                not self.s.CLOUD_ENABLED
                or not p.cloud
                or self.s.TENANT_INFERENCE.get(tenant) != p
                or not p.daily_micro_usd
                or not 1024 <= context <= 1000000
            ):
                raise InferenceError("forbidden")
            bound = micros(self.s, p, context, self.s.INFERENCE_OUTPUT)
        key = uuid4().hex
        try:
            with closing(self.connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                day = int(time.time() // 86400)
                if db.execute(
                    "SELECT 1 FROM inference_usage WHERE day>? LIMIT 1", (day,)
                ).fetchone():
                    raise InferenceError("unavailable")
                db.execute("DELETE FROM inference_usage WHERE day<?", (day - 7,))
                n, cost = db.execute(
                    """SELECT count(*),coalesce(sum(coalesce(charged,reserved)),0)
                    FROM inference_usage WHERE tenant=? AND day=?""",
                    (tenant, day),
                ).fetchone()
                if n >= p.requests or (bound and cost + bound > p.daily_micro_usd):
                    raise InferenceError("quota")
                db.execute(
                    "INSERT INTO inference_usage VALUES(?,?,?,?,?,NULL)",
                    (key, tenant, day, p.deployment, bound),
                )
        except sqlite3.Error:
            raise InferenceError("unavailable") from None
        return key

    def settle(self, key: str, tenant: str, p: TenantInference, amount: int) -> None:
        # A failed or duplicate settlement cannot lower an existing charge.
        try:
            with closing(self.connect()) as db, db:
                db.execute(
                    """UPDATE inference_usage SET charged=? WHERE id=? AND tenant=?
                  AND deployment=? AND charged IS NULL AND ? BETWEEN 0 AND reserved""",
                    (amount, key, tenant, p.deployment, amount),
                )
        except sqlite3.Error:
            return
