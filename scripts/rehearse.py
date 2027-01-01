"""Run a local recovery exercise using only new projects, data and credentials."""

import json
import os
import secrets
import ssl
import subprocess
import time
from pathlib import Path

import httpx

from scripts.local_tls import create
from scripts.snapshot import run
from scripts.verify_workspace import PROVISION


def main():
    tag = secrets.token_hex(5)
    source = "trial" + tag
    target = "recover" + tag
    archive = "copy" + tag
    tls = Path(os.environ["ATLAS_TLS_DIR"]).resolve()
    create(tls)
    empty = tls.parent / ("atlas-" + tag + ".env")
    empty.touch(exist_ok=False)
    env = dict(
        os.environ, ATLAS_WORKLOAD="synthetic", ATLAS_DAILY_LIMIT="1", ATLAS_HTTPS_PORT="18443"
    )
    password = secrets.token_urlsafe(24)
    name = "owner" + tag
    print("projects", source, target, archive, flush=True)

    def compose(project, *args):
        subprocess.run(
            [
                "docker",
                "compose",
                "--env-file",
                str(empty),
                "-p",
                project,
                "-f",
                "compose.production.yml",
                *args,
            ],
            check=True,
            env=env,
        )

    def start(project):
        compose(project, "up", "-d", "--no-build", "--wait", "--wait-timeout", "100")
        actual = subprocess.check_output(
            ["docker", "port", project + "-proxy-1", "8443/tcp"], text=True
        )
        assert actual.strip() == "127.0.0.1:18443"

    def login(c, suffix):
        data = c.post(
            "/auth/login", json={"user_id": name + suffix, "password": password}
        ).raise_for_status()
        return {"Authorization": "Bearer " + data.json()["access_token"]}

    def verify(c, h, expected_lists):
        r = c.post(
            "/query",
            headers=h,
            json={"query": "What is Solar voltage?", "mode": "document", "local_only": True},
        ).raise_for_status()
        assert "18 V" in r.json()["answer"] and r.json()["citations"]
        assert c.get("/analytics/export", headers=h).headers["cache-control"] == "no-store"
        assert c.get("/analytics", headers=login(c, "v")).status_code == 403
        other = login(c, "b")
        assert c.get("/documents", headers=other).json() == []
        time.sleep(0.2)
        scoped = c.get("/analytics", headers=other).raise_for_status().json()
        assert scoped["requests"] == expected_lists
        assert scoped["counts"]["operation"] == {"list": expected_lists}
        assert c.get("/analytics", headers={**h, "X-Tenant-Id": "other"}).status_code == 403

    ctx = ssl.create_default_context(cafile=str(tls / "server.pem"))

    def client():
        return httpx.Client(
            base_url="https://127.0.0.1:18443", verify=ctx, trust_env=False, timeout=65
        )

    general = {"query": "Say hello.", "mode": "general", "local_only": True}
    try:
        compose(
            source, "run", "--rm", "--no-deps", "app", "python", "-m", "scripts.manage_auth", "init"
        )
        start(source)
        subprocess.run(
            [
                "docker",
                "exec",
                "-i",
                source + "-app-1",
                "python",
                "-c",
                PROVISION.replace('!= "development"', '!= "production"'),
            ],
            input=json.dumps([name, password]),
            text=True,
            check=True,
        )
        with client() as c:
            page = c.get("/workspace/").raise_for_status()
            assert "frame-ancestors" in page.headers["content-security-policy"]
            assert (
                c.get("/analytics/metrics").status_code == 401
                and c.post("/user", json={}).status_code == 403
            )
            assert c.get("/docs").status_code in (401, 404)
            h = login(c, "")
            c.post(
                "/upload-doc",
                headers=h,
                files={"file": ("solar.csv", b"unit,voltage\nSolar,18 V")},
                data={"file_type": "csv"},
            ).raise_for_status()
            verify(c, h, 1)
            c.post("/query", headers=h, json=general).raise_for_status()
            time.sleep(0.3)
            count = c.get("/analytics", headers=h).json()["requests"]
            assert count >= 3
    finally:
        compose(source, "stop")
    for action, project in [("backup", source), ("restore", target)]:
        t = time.monotonic()
        run(action, project, archive)
        print(action, round(time.monotonic() - t, 3), flush=True)
    try:
        t = time.monotonic()
        start(target)
        with client() as c:
            assert c.get("/auth/me", headers=h).status_code == 401
            h = login(c, "")
            assert c.get("/analytics", headers=h).json()["requests"] == count
            verify(c, h, 2)
            r = c.post("/query", headers=h, json=general)
            assert r.status_code == 429 and r.json()["error_code"] == "INFERENCE_QUOTA"
            print(
                "TLS, isolation, roles, session invalidation, retrieval, citations, quota and",
                count,
                "events verified. Startup plus checks",
                round(time.monotonic() - t, 3),
            )
    finally:
        compose(target, "stop")


if __name__ == "__main__":
    main()
