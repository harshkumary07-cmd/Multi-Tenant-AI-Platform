"""Request-local allowlisted measurements. No bodies, arbitrary labels or account IDs."""

import logging
import math
import sqlite3
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import closing, contextmanager
from contextvars import ContextVar
from pathlib import Path
from statistics import mean, median
from threading import Lock
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.models.query_result import QueryResult

LABELS = {
    "lookup": "hit miss error bypass discarded",
    "admission": "stored rejected error bypass",
    "invalidation": "ok error",
    "path": "extract general ranked_highlights abstain clarify legacy cached",
    "route": "DIRECT RETRIEVE",
    "answer": "answered partial conflicting insufficient ambiguous general unverified",
    "verification": "extract validated_copy invalid_output_extract budget_extract none",
    "provider": "ollama openai anthropic gemini",
    "model": "tinyllama:latest mistral:latest llama3:latest",
    "usage": "reported estimate unknown none",
    "generation": "success failed",
    "failure": "timeout unavailable server rate_limit model_unavailable invalid_order quota circuit_open forbidden context deadline capacity document_policy credentials grounding_required",
    "fallback": "yes",
    "type": "pdf png jpeg csv",
    "layout": "digital scanned mixed image csv",
    "extraction": "duplicate partial complete",
    "search": "legacy dense bm25 hybrid",
    "mode": "legacy verified extract",
    "error": "client server limit timeout",
}
MEASURES = {
    "request_ms",
    "retrieval_ms",
    "cache_ms",
    "generation_ms",
    "grounding_ms",
    "extraction_ms",
    "embedding_ms",
    "index_ms",
    "ocr_ms",
    "ingestion_ms",
    "tokens",
    "estimated_usd",
    "pages",
    "chunks",
    "warnings",
    "retrieved",
    "used",
}
Operation = Literal["query", "upload", "list", "delete", "logout"]
OPERATIONS: dict[tuple[str, str], Operation] = {
    ("POST", "/query"): "query",
    ("POST", "/upload-doc"): "upload",
    ("GET", "/documents"): "list",
    ("DELETE", "/documents"): "delete",
    ("POST", "/auth/logout"): "logout",
}


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    version: Literal[1] = 1
    correlation: str = Field(pattern=r"^req_[a-f0-9]{32}$")
    operation: Operation
    status: int = Field(ge=100, le=599)
    labels: dict[str, str]
    values: dict[str, float]

    @model_validator(mode="after")
    def safe(self) -> "Event":
        if any(
            k not in LABELS or v not in [*LABELS[k].split(), "other"]
            for k, v in self.labels.items()
        ):
            raise ValueError("Invalid category")
        if any(k not in MEASURES or not 0 <= v <= 1e12 for k, v in self.values.items()):
            raise ValueError("Invalid measurement")
        if "request_ms" not in self.values or (
            "tokens" in self.values and self.labels.get("usage") not in {"reported", "estimate"}
        ):
            raise ValueError("Missing timing or provenance")
        return self


class Trace:
    def __init__(self) -> None:
        self.labels: dict[str, str] = {}
        self.values: dict[str, float] = {}


current: ContextVar[Trace | None] = ContextVar("trace", default=None)


def mark(**fields: object) -> None:
    trace = current.get()
    if trace is None:
        return
    for k, v in fields.items():
        if k in LABELS and isinstance(v, str):
            trace.labels[k] = v if v in LABELS[k].split() else "other"
        elif k in MEASURES and isinstance(v, float | int) and 0 <= v <= 1e12:
            trace.values[k] = v


@contextmanager
def timed(key: str) -> Iterator[None]:
    start = time.perf_counter()
    try:
        yield
    finally:
        trace = current.get()
        if trace is not None:
            mark(**{key: trace.values.get(key, 0) + (time.perf_counter() - start) * 1000})


def answer(result: QueryResult) -> None:
    x = result.execution
    mark(
        route=result.route,
        answer=result.answer_status,
        verification=result.verification,
        path="cached" if result.cache_hit else x.path if x else "legacy",
        retrieved=result.chunks_retrieved,
        used=result.chunks_used,
    )
    if result.cache_hit:
        return
    if x:
        mark(
            provider=x.provider, model=x.model, usage=x.usage_source, estimated_usd=x.estimated_usd
        )
        if x.fallback:
            mark(fallback="yes", failure=x.fallback)
        if x.usage_source in ("reported", "estimate"):
            mark(tokens=result.token_usage.total_tokens)
        if x.requests and x.usage_source in ("reported", "estimate"):
            mark(generation="success", generation_ms=x.generation_ms)
    elif result.token_usage.total_tokens:
        mark(usage="unknown")


def distribution(samples: list[float]) -> dict[str, float]:
    if not samples:
        return {"n": 0}
    data = sorted(samples)
    return {
        "n": len(data),
        "mean": mean(data),
        "min": data[0],
        "max": data[-1],
        "p50": median(data),
        "p95": data[math.ceil(0.95 * len(data)) - 1],
        "p99": data[math.ceil(0.99 * len(data)) - 1],
    }


class Store:
    """A bounded synchronous writer called off the event loop after the final response."""

    def __init__(
        self, path: Path, days: int = 30, workload: str = "application", enabled: bool = True
    ):
        self.path = path.absolute()
        if workload not in ("application", "synthetic") or not 1 <= days <= 90:
            raise ValueError("Invalid collection policy")
        self.days = days
        self.workload = workload
        self.enabled = enabled
        self.lock = Lock()
        self.writer = Lock()
        self.connection: sqlite3.Connection | None = None
        self.drops: Counter[str] = Counter()
        self.last_write_ms: dict[str, float] = {}
        self.available = False
        self.pending: dict[str, float] = {}
        self.drop_overflow = False
        if enabled:
            self.initialize()

    def initialize(self) -> None:
        try:
            with closing(sqlite3.connect(self.path, timeout=0.1)) as db:
                db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, tenant TEXT, workload TEXT, ts REAL, body TEXT);
            CREATE INDEX IF NOT EXISTS scoped ON events(tenant,workload,ts);
            CREATE INDEX IF NOT EXISTS owners ON events(tenant,workload,id);
            CREATE INDEX IF NOT EXISTS expiry ON events(ts);
            CREATE TABLE IF NOT EXISTS evictions(
                tenant TEXT, workload TEXT, ts REAL, PRIMARY KEY(tenant,workload));
            CREATE INDEX IF NOT EXISTS lost ON evictions(ts);
            """)
                db.execute("DELETE FROM events WHERE ts<?", (time.time() - 86400 * self.days,))
                db.commit()
            self.available = True
        except sqlite3.Error:
            self.available = False

    def close(self) -> None:
        with self.writer:
            if self.connection is not None:
                self.connection.close()
                self.connection = None

    def write(self, tenant: str, event: Event) -> None:
        if not self.enabled:
            return
        start = time.perf_counter()
        # Allow a short WAL checkpoint to finish. Keep the wait bounded because
        # the worker retains its admission lease until this flush returns.
        if not self.writer.acquire(timeout=0.2):
            self.drop(tenant)
            return
        try:
            self._write(tenant, event, start)
        finally:
            self.writer.release()

    def _write(self, tenant: str, event: Event, start: float) -> None:
        try:
            if not self.available:
                self.initialize()
            if not self.available:
                raise sqlite3.OperationalError
            now = time.time()
            if self.connection is None:
                self.connection = sqlite3.connect(self.path, timeout=0.05, check_same_thread=False)
                self.connection.execute("PRAGMA synchronous=NORMAL")
                self.connection.execute("PRAGMA wal_autocheckpoint=128")
            with self.connection as db:
                db.execute(
                    "INSERT INTO events(tenant,workload,ts,body) VALUES(?,?,?,?)",
                    (tenant, self.workload, now, event.model_dump_json()),
                )
                db.execute("DELETE FROM events WHERE ts<?", (now - 86400 * self.days,))
                # Keep only the latest eviction per scope. Never expose another tenant's count.
                db.execute("DELETE FROM evictions WHERE ts<?", (now - 86400 * self.days,))
                with self.lock:
                    pending = dict(self.pending)
                db.executemany(
                    """INSERT INTO evictions VALUES(?,?,?)
                    ON CONFLICT(tenant,workload) DO UPDATE SET ts=max(ts,excluded.ts)""",
                    [(key, self.workload, stamp) for key, stamp in pending.items()],
                )
                # New writes can exceed the global cap by one. Reclaim from the
                # largest partition, breaking ties by oldest surviving row.
                if db.execute("SELECT count(*) FROM events").fetchone()[0] > 50000:
                    victim = db.execute("""SELECT min(id) FROM events GROUP BY tenant,workload
                        ORDER BY count(*) DESC,min(id) LIMIT 1""").fetchone()[0]
                    db.execute(
                        """INSERT INTO evictions SELECT tenant,workload,ts
                        FROM events WHERE id=? ON CONFLICT(tenant,workload)
                        DO UPDATE SET ts=max(ts,excluded.ts)""",
                        (victim,),
                    )
                    db.execute("DELETE FROM events WHERE id=?", (victim,))
                if pending or db.execute("SELECT count(*) FROM evictions").fetchone()[0] > 50000:
                    # Retain a conservative warning if even the marker budget overflows.
                    overflow = db.execute(
                        "SELECT ts FROM evictions ORDER BY ts DESC LIMIT 1 OFFSET 50000"
                    ).fetchone()
                    if overflow:
                        db.execute("""DELETE FROM evictions WHERE rowid IN
                            (SELECT rowid FROM evictions WHERE tenant!=''
                             ORDER BY ts DESC LIMIT -1 OFFSET 49999)""")
                        db.execute("INSERT OR REPLACE INTO evictions VALUES('','',?)", (now,))
            with self.lock:
                for key, stamp in pending.items():
                    if self.pending.get(key) == stamp:
                        del self.pending[key]
                if len(self.last_write_ms) < 4096 or tenant in self.last_write_ms:
                    self.last_write_ms[tenant] = (time.perf_counter() - start) * 1000
        except Exception:
            self.drop(tenant)
            if self.connection is not None:
                self.connection.close()
                self.connection = None

    def drop(self, tenant: str) -> None:
        with self.lock:
            if tenant in self.drops or len(self.drops) < 4096:
                self.drops[tenant] += 1
                self.pending[tenant] = time.time()
            else:
                self.drop_overflow = True

    def report(self, tenant: str, hours: int) -> dict[str, Any]:
        if hours not in (1, 24, 168, 720):
            raise ValueError("Invalid interval")
        if not self.enabled or not self.available:
            raise sqlite3.OperationalError
        now = time.time()
        seconds = min(hours, self.days * 24) * 3600
        with closing(
            sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=0.25)
        ) as db:
            db.execute("BEGIN")
            evicted = (
                db.execute(
                    """SELECT 1 FROM evictions WHERE ts>=? AND
                ((tenant=? AND workload=?) OR (tenant='' AND workload='')) LIMIT 1""",
                    (now - seconds, tenant, self.workload),
                ).fetchone()
                is not None
            )
            rows = db.execute(
                """SELECT ts,body FROM events WHERE tenant=? AND workload=? AND ts BETWEEN ? AND ?
        ORDER BY ts DESC,id DESC LIMIT 5001""",
                (tenant, self.workload, now - seconds, now),
            ).fetchall()
        result = aggregate(
            [(t, Event.model_validate_json(b).model_dump()) for t, b in rows[:5000]], now, seconds
        )
        with self.lock:
            drops = self.drops[tenant]
            last_write = self.last_write_ms.get(tenant)
            overflow = self.drop_overflow
        clipped = seconds < hours * 3600
        return dict(
            result,
            incomplete=bool(evicted or clipped or drops or overflow or len(rows) > 5000),
            retention_limited=evicted or clipped,
            collection_gap=evicted,
            drop_tracking_limited=overflow,
            workload=self.workload,
            truncated=len(rows) > 5000,
            retention_days=self.days,
            drops_since_start=drops,
            last_write_ms=last_write,
        )


def aggregate(rows: list[tuple[float, dict[str, Any]]], now: float, seconds: int) -> dict[str, Any]:
    counts: dict[str, Counter[str]] = {}
    samples: dict[str, list[float]] = {}
    volume: Counter[int] = Counter()
    totals: Counter[str] = Counter()

    def count(key: str, value: str) -> None:
        counts.setdefault(key, Counter())[value] += 1

    for ts, e in rows:
        op = e["operation"]
        status = e["status"]
        state = "failed" if status >= 500 else "rejected" if status >= 400 else "success"
        count("operation", op)
        count("outcome", state)
        count(op + "_outcome", state)
        count("http", str(status // 100) + "xx")
        volume[min(11, int((ts - (now - seconds)) // (seconds / 12)))] += 1
        labels = e["labels"]
        values = e["values"]
        for key, v in labels.items():
            count(key, v)
        for key, x in values.items():
            if key.endswith("_ms"):
                samples.setdefault(key, []).append(x)
            elif key == "tokens":
                totals[labels["usage"] + "_tokens"] += x
            else:
                totals[key] += x
        samples.setdefault(op + "_ms", []).append(values["request_ms"])
        if op == "query":
            if "lookup" in labels:
                samples.setdefault(labels["lookup"] + "_request_ms", []).append(
                    values["request_ms"]
                )
            if labels.get("model"):
                samples.setdefault(labels["model"] + "_request_ms", []).append(values["request_ms"])
            if "estimated_usd" in values:
                cost = "estimated"
            elif (
                labels.get("provider") == "ollama"
                or labels.get("path") == "cached"
                or labels.get("usage") == "none"
            ):
                cost = "no_cloud"
            else:
                cost = "unknown"
            count("cost", cost)
    lookups = counts.get("lookup", Counter())
    n = lookups["hit"] + lookups["miss"]
    return dict(
        version=1,
        as_of=now,
        seconds=seconds,
        latest=rows[0][0] if rows else None,
        requests=len(rows),
        per_hour=len(rows) * 3600 / seconds,
        counts=counts,
        totals=totals,
        cache_n=n,
        hit_rate=lookups["hit"] / n if n else None,
        latency={k: distribution(v) for k, v in samples.items()},
        volume=[volume[i] for i in range(12)],
    )


class Observe:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        operation = OPERATIONS.get((scope["method"], scope["path"]))
        request = Request(scope)
        store: Store | None = getattr(request.app.state, "telemetry", None)
        auth_route = scope["path"] in {"/auth/login", "/auth/me", "/user"}
        if (not operation and not auth_route) or not store or not store.enabled:
            await self.app(scope, receive, send)
            return
        start = time.perf_counter()
        trace = Trace()
        token = current.set(trace)
        request.state.request_id = "req_" + uuid4().hex
        status = 500

        async def observe(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", []).append(
                    (b"x-request-id", request.state.request_id.encode())
                )
            await send(message)

        try:
            await self.app(scope, receive, observe)
        finally:
            current.reset(token)
            ctx = getattr(request.state, "auth", None)
            logging.getLogger(__name__).info(
                "operation completed",
                extra={
                    "correlation": request.state.request_id,
                    "operation": operation or "identity",
                    "status": status,
                    "authenticated": bool(ctx),
                },
            )
            if ctx and operation:
                try:
                    if status >= 400:
                        trace.labels["error"] = (
                            "limit"
                            if status in (413, 429)
                            else "timeout"
                            if status == 504
                            else "server"
                            if status >= 500
                            else "client"
                        )
                    if operation == "query":
                        trace.labels.setdefault("lookup", "bypass")
                        trace.labels.setdefault(
                            "admission",
                            "rejected" if trace.labels["lookup"] == "miss" else "bypass",
                        )
                    trace.values["request_ms"] = (time.perf_counter() - start) * 1000
                    event = Event(
                        correlation=request.state.request_id,
                        operation=operation,
                        status=status,
                        labels=trace.labels,
                        values=trace.values,
                    )
                    await run_in_threadpool(store.write, ctx.tenant_id, event)
                except Exception:
                    store.drop(ctx.tenant_id)
