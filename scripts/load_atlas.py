"""Bounded synthetic, loopback-only acceptance workload. No external endpoints."""

import argparse
import json
import os
import secrets
import shutil
import subprocess
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from app.telemetry import distribution
from scripts.measure_analytics import SETUP, inside, snapshot

PROJECT = os.environ.get("ATLAS_TEST_PROJECT", "atlas09load")
if PROJECT not in {
    "atlas09load",
    "atlas09final",
    "atlas09dns",
    "atlas09secure",
    "atlas10audit",
    "atlas10release",
}:
    raise ValueError("Dedicated synthetic projects only")
APP = PROJECT + "-app-1"
URL = "http://127.0.0.1:18473"
QUESTION = "What is Solar voltage?"


def check():
    if (
        subprocess.check_output(["docker", "port", APP, "8000/tcp"], text=True).strip()
        != "127.0.0.1:18473"
    ):
        raise RuntimeError("Unexpected binding")
    if shutil.disk_usage(Path.cwd()).free < 8 * 1024**3:
        raise RuntimeError("Low disk headroom")
    state = snapshot(APP)
    if state["memory"] > 2 * 1024**3 or state["bytes"] > 256 * 1024**2:
        raise RuntimeError("Stop at safety threshold")
    return state


def account():
    name = "lab" + secrets.token_hex(6)
    password = secrets.token_urlsafe(24)
    inside(APP, SETUP, json.dumps([name, password, True]))
    c = httpx.Client(base_url=URL, trust_env=False, timeout=65)
    start = time.perf_counter()
    token = (
        c.post("/auth/login", json={"user_id": name, "password": password})
        .raise_for_status()
        .json()
    )
    print("login_ms", round((time.perf_counter() - start) * 1000, 2))
    c.headers["Authorization"] = "Bearer " + token["access_token"]
    return c


def upload(c, value):
    return c.post(
        "/upload-doc",
        files={"file": ("fixture.csv", f"unit,voltage\nSolar,{value} V".encode())},
        data={"file_type": "csv"},
    )


def run(seconds):
    check()
    clients = [account(), account()]
    values = [18, 73]

    def work(item):
        op, i = item
        j = i % 2
        c = clients[j]
        start = time.perf_counter()
        if op in ("hit", "miss", "general"):
            question = (
                QUESTION
                if op == "hit"
                else (
                    "Say hello."
                    if op == "general"
                    else "What is warranty " + secrets.token_hex(5) + "?"
                )
            )
            r = c.post(
                "/query",
                json=dict(
                    mode="general" if op == "general" else "document",
                    query=question,
                    local_only=True,
                ),
            )
        elif op == "duplicate":
            r = upload(c, values[j])
        else:
            r = c.get({"analytics": "/analytics", "identity": "/auth/me", "list": "/documents"}[op])
        latency = 1000 * (time.perf_counter() - start)
        if r.status_code in (429, 503) and r.headers.get("retry-after"):
            return latency, "limited", 0
        r.raise_for_status()
        body = r.json()
        if op == "hit":
            assert (
                str(values[j]) + " V" in body["answer"]
                and str(values[1 - j]) + " V" not in body["answer"]
            )
        if op == "analytics":
            assert body["workload"] == "synthetic"
        return latency, "ok", int(body.get("cache_hit", False)) if isinstance(body, dict) else 0

    def phase(name, width, items):
        before = check()
        start = time.perf_counter()
        with ThreadPoolExecutor(width) as pool:
            results = list(pool.map(work, items))
        elapsed = time.perf_counter() - start
        after = check()
        counts = Counter(x[1] for x in results)
        print(
            name,
            width,
            dict(counts),
            round(len(results) / elapsed, 2),
            "rps",
            {k: round(v, 2) for k, v in distribution([x[0] for x in results]).items()},
            "hits",
            sum(x[2] for x in results),
            "cpu_s",
            round((after["cpu"] - before["cpu"]) / 1e6, 3),
            "rss_cgroup",
            after["memory"],
            "db",
            after["bytes"],
            flush=True,
        )

    with ThreadPoolExecutor(2) as pool:
        for r in pool.map(upload, clients, values):
            r.raise_for_status()
    for j in range(2):
        work(("hit", j))
    mixed = ["hit", "identity", "analytics", "miss", "list", "hit", "duplicate", "hit"]
    if not seconds:
        for op in ("identity", "hit", "miss", "duplicate", "analytics", "general"):
            phase(op, 1, [(op, i) for i in range(2 if op == "general" else 12)])
        for width in (1, 5, 10, 20):
            phase("mixed", width, [(mixed[i % 8], i // 8 + i) for i in range(80)])
    else:
        start = time.monotonic()
        n = 0
        with ThreadPoolExecutor(4) as pool:
            results = []
            while time.monotonic() - start < seconds:
                if n % 30 == 0:
                    print("sample", round(time.monotonic() - start, 2), check(), flush=True)
                results.extend(
                    pool.map(work, [(mixed[(n * 4 + i) % 8], n // 2 + i) for i in range(4)])
                )
                n += 1
                time.sleep(max(0, min(1, start + n - time.monotonic())))
            print(
                "soak",
                time.monotonic() - start,
                check(),
                Counter(x[1] for x in results),
                distribution([x[0] for x in results]),
                "hits",
                sum(x[2] for x in results),
            )
    for c in clients:
        d = c.get("/analytics").raise_for_status().json()
        print(
            "tenant",
            d["requests"],
            d["counts"].get("lookup"),
            d["drops_since_start"],
            {k: round(v["p50"], 3) for k, v in d["latency"].items()},
        )
        c.post("/auth/logout").raise_for_status()
        c.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, choices=[0, 30, 600], default=0)
    run(parser.parse_args().seconds)
