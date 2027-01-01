"""Paired loopback checks only on dedicated synthetic Compose projects."""

import json
import secrets
import subprocess
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import httpx

from app.telemetry import distribution

SETUP = """
from app.services.auth_service import AuthService
from app.config.settings import get_settings
import json,sys
s=get_settings()
u,p,enabled=json.load(sys.stdin)
assert s.APP_ENV=="development" and s.TELEMETRY_WORKLOAD=="synthetic"
assert not s.CLOUD_ENABLED and not s.TENANT_INFERENCE and s.TELEMETRY_ENABLED==enabled
AuthService(s).provision(u,p)
"""


def inside(container, program, data=""):
    return subprocess.check_output(
        ["docker", "exec", "-i", container, "python", "-c", program], text=True, input=data
    ).strip()


def snapshot(container):
    return json.loads(
        inside(
            container,
            """
from pathlib import Path
import json
cgroup=Path('/sys/fs/cgroup')
print(json.dumps(dict(bytes=sum(p.stat().st_size for p in Path('/app/data').glob('*.events.sqlite3*')),
memory=int((cgroup/'memory.current').read_text()),
cpu=int((cgroup/'cpu.stat').read_text().split()[1]))))
""",
        )
    )


def run():
    markers = [secrets.token_hex(16) for _ in range(4)] + [
        str(100000000000 + secrets.randbelow(900000000000))
    ]
    clients = []
    for enabled in (False, True):
        port = 18473 if enabled else 18474
        container = "atlas08audit-app-1" if enabled else "atlas08control-app-1"
        assert (
            subprocess.check_output(["docker", "port", container, "8000/tcp"], text=True).strip()
            == f"127.0.0.1:{port}"
        )
        c = httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=60)
        user = "measurement" + secrets.token_hex(6)
        inside(container, SETUP, json.dumps([user, markers[0], enabled]))
        auth = (
            c.post("/auth/login", json=dict(user_id=user, password=markers[0]))
            .raise_for_status()
            .json()
        )
        c.headers["Authorization"] = "Bearer " + auth["access_token"]
        clients.append((container, c))
        assert c.get("/analytics").status_code == (200 if enabled else 503)
        c.post(
            "/upload-doc",
            files={
                "file": (
                    markers[1] + ".csv",
                    f"unit,voltage,note\nSolar,{markers[4]} V,{markers[2]}".encode(),
                )
            },
            data={"file_type": "csv"},
        ).raise_for_status()
        c.post(
            "/query", json=dict(query="What is station warranty for "+markers[3], mode="document", local_only=True)
        ).raise_for_status()
        answer = (
            c.post(
                "/query",
                json=dict(query="What is Solar voltage?", mode="document", local_only=True),
            )
            .raise_for_status()
            .json()
        )
        assert markers[4] in (answer["answer"] or "")
        bad = c.post("/query", json=dict(query="invalid", tenant_id="invalid"))
        assert bad.status_code == 422
    times = defaultdict(list)

    def measure(c, op, index):
        start = time.perf_counter()
        if op == "upload":
            r = c.post(
                "/upload-doc",
                files={"file": ("probe.csv", f"item,code\nSample,{index}".encode())},
                data={"file_type": "csv"},
            )
        elif op == "analytics":
            r = c.get("/analytics")
        else:
            q = "What is Solar voltage?" if op == "hit" else f"What is station {index} warranty?"
            r = c.post("/query", json=dict(query=q, mode="document", local_only=True))
            assert r.json()["cache_hit"] == (op == "hit")
        r.raise_for_status()
        return 1000 * (time.perf_counter() - start)

    for i in range(3):
        for _, c in clients:
            measure(c, "miss", 900 + i)
    before = [snapshot(k) for k, _ in clients]
    for op, n in [("hit", 40), ("miss", 24), ("upload", 10)]:
        for i in range(n):
            for name, c in clients[:: 1 if i % 2 else -1]:
                times[name + op].append(measure(c, op, i + 100))
    for (name, _), old in zip(clients, before, strict=True):
        new = snapshot(name)
        print(name, "delta", {k: new[k] - old[k] for k in old})
    c = clients[1][1]
    for i in range(20):
        times["analytics"].append(measure(c, "analytics", i))
    with ThreadPoolExecutor(4) as pool:
        assert list(pool.map(lambda _: c.get("/documents").status_code, range(12))) == [200] * 12
    time.sleep(0.3)
    report = c.get("/analytics/export").raise_for_status()
    summary = report.json()
    assert summary["requests"] == 93 and summary["drops_since_start"] == 0, summary["requests"]
    assert summary["counts"]["lookup"] == {"hit": 40, "miss": 29, "bypass": 1}
    print(
        "reconciled",
        summary["counts"]["operation"],
        summary["counts"]["lookup"],
        "last write",
        summary["last_write_ms"],
    )
    for k, v in times.items():
        print(k, {key: round(val, 3) for key, val in distribution(v).items()})
    logs = subprocess.check_output(["docker", "logs", clients[1][0]], stderr=subprocess.STDOUT)
    database = inside(
        clients[1][0],
        """
from pathlib import Path
import sys,json
needles=json.load(sys.stdin)
print(any(v.encode() in f.read_bytes() for f in Path('/app/data').glob('*.events.sqlite3*') for v in needles))
""",
        json.dumps([*markers, c.headers["Authorization"][7:]]),
    )
    assert database == "False" and not any(
        m.encode() in logs + report.content for m in [*markers, c.headers["Authorization"][7:]]
    )
    print("canaries absent")
    for _, c in clients:
        c.post("/auth/logout").raise_for_status()
        c.close()


if __name__ == "__main__":
    run()
