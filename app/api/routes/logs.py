"""Owners can read only their authenticated tenant's bounded aggregates."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from app.config.dependencies import get_current_user_id
from app.evaluation import DEFINITIONS, read_runs
from app.telemetry import Store

router = APIRouter(dependencies=[Depends(get_current_user_id)])
Tenant = Annotated[str, Depends(get_current_user_id)]


def report(request: Request, tenant: str, hours: int) -> dict[str, Any]:
    if (
        hours not in (1, 24, 168, 720)
        or any(k != "hours" for k in request.query_params)
        or len(request.query_params.getlist("hours")) > 1
    ):
        raise HTTPException(422, "Unsupported analytics filter")
    store: Store = request.app.state.telemetry
    try:
        return store.report(tenant, hours)
    except Exception:
        raise HTTPException(503, "Collection unavailable") from None


@router.get("/analytics")
def analytics(request: Request, tenant: Tenant, hours: int = 24) -> dict[str, Any]:
    return report(request, tenant, hours)


@router.get("/analytics/evaluations")
def evaluations(request: Request) -> dict[str, Any]:
    if request.query_params:
        raise HTTPException(422, "Unsupported filter")
    try:
        runs = read_runs(request.app.state.telemetry.path.with_name("evaluations.json"))
        return {
            "definitions": DEFINITIONS,
            "runs": [dict(r.model_dump(), settings=r.config()) for r in reversed(runs)],
        }
    except Exception:
        raise HTTPException(503, "Evaluation archive unavailable") from None


@router.get("/analytics/export")
def export(request: Request, tenant: Tenant, hours: int = 24) -> JSONResponse:
    data = report(request, tenant, hours)
    data["definitions"] = {
        "hit_rate": "hits / (hits + misses)",
        "latency": "ms, median p50, nearest-rank p95/p99",
        "volume": "12 consecutive equal bins, oldest first",
        "time": "UTC epoch seconds",
    }
    return JSONResponse(data, headers={"Content-Disposition": "attachment; filename=atlas.json"})


@router.get("/analytics/metrics", response_class=PlainTextResponse)
def metrics(request: Request, tenant: Tenant, hours: int = 24) -> str:
    data = report(request, tenant, hours)
    lines = [
        "# TYPE atlas_synthetic_workload gauge",
        f"atlas_synthetic_workload {int(data['workload'] == 'synthetic')}",
        "# TYPE atlas_window_incomplete gauge",
        f"atlas_window_incomplete {int(data['incomplete'])}",
        "# TYPE atlas_window_requests gauge",
        f"atlas_window_requests {data['requests']}",
        "# TYPE atlas_operation_requests gauge",
    ]
    for op, n in data["counts"].get("operation", {}).items():
        lines.append(f'atlas_operation_requests{{operation="{op}"}} {n}')
    return "\n".join(lines) + "\n"


@router.get("/logs")
def get_logs(request: Request, user_id: Tenant) -> dict[str, Any]:
    data = report(request, user_id, 24)
    latency = data["latency"].get("request_ms", {})
    counts = data["counts"]
    lookup = counts.get("lookup", {})
    routes = counts.get("route", {})
    return dict(
        user_id=user_id,
        note=(
            "Incomplete sample of retained operations, last 24 hours"
            if data["incomplete"]
            else "Retained authenticated operations, last 24 hours"
        )
        + (" (synthetic)" if data["workload"] == "synthetic" else ""),
        request_metrics=dict(
            total_requests=data["requests"],
            avg_latency_ms=latency.get("mean"),
            p95_latency_ms=latency.get("p95"),
        ),
        cache_statistics=dict(
            hit_rate_pct=data["hit_rate"] * 100 if data["cache_n"] else None,
            cache_hits=lookup.get("hit", 0),
            cache_misses=lookup.get("miss", 0),
        ),
        route_decisions=dict(
            direct_count=routes.get("DIRECT", 0), retrieve_count=routes.get("RETRIEVE", 0)
        ),
        documents=dict(
            total_uploaded=counts.get("upload_outcome", {}).get("success", 0),
            total_chunks_stored=data["totals"].get("chunks", 0),
        ),
        recent_events=[],
        error_summary=counts.get("error", {}),
    )
