"""Opt-in host verification using a dedicated local Redis and Ollama TinyLlama.

Run python -m scripts.verify_runtime --redis-port PORT from the project root.
The caller supplies an isolated Redis. Only synthetic tenant keys with normal
cache TTLs are written. Host mode never stops an external daemon.
--compose instead exercises and restarts an isolated rag02b project.
Use a new project with synthetic data only, as described in README section 12.
"""

import argparse
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import redis


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def compose(*args, payload=None):
    result = subprocess.run(
        ["docker", "compose", *args],
        input=payload,
        capture_output=True,
        timeout=240,
        check=True,
        text=True,
    )
    return result.stdout.strip()


def verify_stack(prefix="rag02b"):
    project = os.environ.get("COMPOSE_PROJECT_NAME", "")
    if not re.fullmatch(prefix + r"[a-z0-9]{4,32}", project):
        raise ValueError("Set a dedicated test project for this verification mode")
    config = json.loads(compose("config", "--format", "json"))
    assert config["name"] == project
    services = config["services"]
    assert set(services) == {"app", "redis", "chromadb"}
    for name, service in services.items():
        assert not service.get("container_name")
        assert all(m["type"] == "volume" for m in service.get("volumes", []))
        if name != "app":
            assert not service.get("ports")
    for volume in config["volumes"].values():
        assert volume["name"].startswith(project + "_") and not volume.get("external")
    env = services["app"]["environment"]
    assert env["APP_ENV"] == "development" and env["LLM_PROVIDER"] == "ollama"
    assert env["LLM_MODEL_NAME"] == "tinyllama:latest"
    [binding] = services["app"]["ports"]
    assert binding["host_ip"] == "127.0.0.1"
    assert compose("port", "app", "8000") == "127.0.0.1:" + str(binding["published"])
    return int(binding["published"])


def identity(action, data):
    # Send synthetic credentials over stdin, never argv or a command log.
    program = """
import json, sys
from app.services.auth_service import AuthService, digest
from app.config.settings import get_settings
a = AuthService(get_settings())
action, data = json.load(sys.stdin)
if action == 'provision':
    print(json.dumps([vars(a.provision(u['user_id'], u['password'])) for u in data]))
else:
    with a.repo.connection(write=True) as db:
        if action == 'expire':
            changed = db.execute('UPDATE sessions SET issued=1,expires=2 WHERE digest=?', (digest(data),))
        elif action == 'viewer':
            changed = db.execute("UPDATE memberships SET role='viewer' WHERE user_id=?", (data,))
        assert changed.rowcount == 1
"""
    return compose("exec", "-T", "app", "python", "-c", program, payload=json.dumps([action, data]))


def verify(d, redis_port):
    stack = redis_port is None
    cp, ap = port(), port()
    assert cp != ap
    if stack:
        ap = verify_stack()
    else:
        r = redis.Redis(host="127.0.0.1", port=redis_port, socket_timeout=2)
        assert r.ping()
    base = f"http://127.0.0.1:{ap}"
    env = dict(
        os.environ,
        APP_ENV="development",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        EMBEDDING_MODEL_NAME="all-MiniLM-L6-v2",
        AUTH_LOGIN_RATE_LIMIT="5",
        LLM_API_KEY="changeme",
        PYTHONPATH=str(Path.cwd()),
        AUTH_DATABASE_PATH=str(d / "auth.db"),
        AUTH_REGISTRATION_ENABLED="false",
        CHROMA_COLLECTION_NAME="probe" + uuid.uuid4().hex[:12],
        CHROMA_HOST="127.0.0.1",
        CHROMA_PORT=str(cp),
        REDIS_HOST="127.0.0.1",
        REDIS_PORT=str(redis_port),
        LLM_PROVIDER="ollama",
        LLM_MODEL_NAME="tinyllama:latest",
        OLLAMA_BASE_URL="http://127.0.0.1:11434",
        LLM_TIMEOUT_SECONDS="100",
        OMP_NUM_THREADS="2",
        LOG_LEVEL="INFO",
        ANONYMIZED_TELEMETRY="False",
        NO_PROXY="127.0.0.1,localhost",
        HF_HUB_DISABLE_TELEMETRY="1",
    )

    from app.config.settings import Settings
    from app.services.auth_service import AuthService, digest

    suffix = uuid.uuid4().hex[:8] if stack else ""
    users = [
        dict(user_id=n + suffix, password=secrets.token_urlsafe(24)) for n in ("ridge", "island")
    ]
    if stack:
        ids = json.loads(identity("provision", users))
    else:
        a = AuthService(Settings(_env_file=None, AUTH_DATABASE_PATH=env["AUTH_DATABASE_PATH"]))
        a.repo.initialize(create=True)
        ids = [vars(a.provision(u["user_id"], u["password"])) for u in users]
    ch = """import uvicorn,os
from chromadb.server.fastapi import FastAPI
from chromadb.config import Settings
uvicorn.run(FastAPI(Settings(is_persistent=True,persist_directory='store',anonymized_telemetry=False)).app(),host='127.0.0.1',port=int(os.environ['CHROMA_PORT']),access_log=False)"""
    procs = {}

    def start(name, **extra):
        args = (
            ["-c", ch]
            if name == "ch"
            else [
                "-m",
                "uvicorn",
                "main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(ap),
                "--no-access-log",
                "--no-proxy-headers",
            ]
        )
        with (d / name).open("ab") as f:
            p = procs[name] = subprocess.Popen(
                [sys.executable, *args], stdout=f, stderr=f, cwd=d, env={**env, **extra}
            )
        with httpx.Client(trust_env=False) as probe:
            for _ in range(180):
                if p.poll() is not None:
                    break
                try:
                    if (
                        probe.get(
                            f"http://127.0.0.1:{cp}/api/v1/heartbeat"
                            if name == "ch"
                            else base + "/health"
                        ).status_code
                        == 200
                    ):
                        print("ready", name, extra.keys(), flush=True)
                        return
                except httpx.HTTPError:
                    pass
                time.sleep(0.5)
        lines = (d / name).read_text(errors="ignore").splitlines()
        print("startup errors", sum("Error:" in line for line in lines[-25:]))
        raise RuntimeError(name)

    def stop(n):
        p = procs.pop(n)
        p.terminate()
        p.wait(10)

    c = httpx.Client(base_url=base, timeout=120, trust_env=False)

    def post(path, status=200, **kw):
        res = c.post(path, **kw)
        assert res.status_code == status, (
            path,
            res.status_code,
            status,
            res.json().get("error_code"),
        )
        return res.json() if res.content else {}

    def login(i):
        return {"Authorization": "Bearer " + post("/auth/login", json=users[i])["access_token"]}

    q = "According to my file, what is the numeric emergency radio channel? Reply with only the number."

    def query(h, question=q, status=200):
        t = time.perf_counter()
        v = post("/query", status, headers=h, json={"query": question})
        return round(1000 * (time.perf_counter() - t), 1), v

    revisions = [0, 0]

    def upload(i):
        revisions[i] += 1
        t = time.perf_counter()
        label = users[i]["user_id"]
        doc = f"manual\nThe emergency radio channel is {nums[i]} at {label} base.\n\nRoutine supplies arrive every Tuesday at the station. Revision {revisions[i]}.\n"
        x = post(
            "/upload-doc",
            201,
            headers=h[i],
            files={"file": (label + ".csv", doc)},
            data={"file_type": "csv"},
        )
        assert x["user_id"] == ids[i]["tenant_id"]
        print("upload", i, round(1000 * (time.perf_counter() - t), 1))

    nums = ["731", "482"]
    try:
        if not stack:
            start("ch")
            start("app")
        h = [login(0), login(1)]
        revoked = login(0)
        post("/auth/logout", 204, headers=revoked)
        expired = login(1)
        if stack:
            identity("expire", expired["Authorization"][7:])
        else:
            with a.repo.connection(write=True) as db:
                db.execute(
                    "UPDATE sessions SET issued=1,expires=2 WHERE digest=?",
                    (digest(expired["Authorization"][7:]),),
                )
        for bad in [{}, revoked, expired, {"X-User-Id": "ridge"}]:
            query(bad, status=401)
        post("/auth/login", 401, json={**users[0], "password": secrets.token_urlsafe(24)})
        for j in range(6):
            post(
                "/auth/login",
                401 if j < 5 else 429,
                json=dict(user_id="bad" + suffix, password=secrets.token_urlsafe(24)),
            )
        for i in range(2):
            upload(i)
        for i in range(2):
            ms, v = query(h[i])
            assert not v["cache_hit"] and {s["source"] for s in v["sources"]} == {
                users[i]["user_id"] + ".csv"
            }
            print(
                "miss ms, correct, foreign",
                ms,
                nums[i] in v["answer"],
                nums[1 - i] in v["answer"],
                flush=True,
            )
            assert nums[1 - i] not in v["answer"]
            assert query(h[i])[1]["cache_hit"]

        def reads():
            if stack:
                raw = compose("exec", "-T", "redis", "redis-cli", "info", "stats")
                stats = {
                    k: int(v) for k, v in re.findall(r"(keyspace_hits|keyspace_misses):(\d+)", raw)
                }
            else:
                stats = r.info("stats")
            return stats["keyspace_hits"] + stats["keyspace_misses"]

        before = reads()
        query({**h[0], "X-Tenant-Id": ids[1]["tenant_id"]}, status=403)
        assert reads() == before
        if stack:
            identity("viewer", ids[1]["user_id"])
        else:
            with a.repo.connection(write=True) as db:
                db.execute(
                    "UPDATE memberships SET role='viewer' WHERE user_id=?", (ids[1]["user_id"],)
                )
        post("/upload-doc", 403, headers=h[1])
        assert c.get("/logs", headers=h[1]).status_code == 403
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(query, h * 10))
        assert all(v["cache_hit"] for _, v in results)
        for index, (_, result) in enumerate(results):
            assert {s["source"] for s in result["sources"]} == {
                users[index % 2]["user_id"] + ".csv"
            }
        print("hits", sorted(ms for ms, _ in results))
        upload(0)
        assert not query(h[0])[1]["cache_hit"] and query(h[1])[1]["cache_hit"]
        print(
            "unanswerable returned nonempty text",
            bool(
                query(h[0], "According to my file, what is the radio station fuel budget?")[1][
                    "answer"
                ]
            ),
            flush=True,
        )
        if stack:
            time.sleep(1.2)
            compose("stop", "redis")
            try:
                upload(0)
                assert not query(h[0])[1]["cache_hit"]
            finally:
                compose("start", "--wait", "redis")
            assert not query(h[0])[1]["cache_hit"] and query(h[1])[1]["cache_hit"]
            assert query(h[0])[1]["cache_hit"]
            print("Redis outage and recovery passed", flush=True)
            compose("stop", "chromadb")
            try:
                query(h[0], status=503)
            finally:
                compose("start", "--wait", "chromadb")
            assert query(h[0])[1]["cache_hit"]
            print("Chroma outage and recovery passed", flush=True)
            compose("stop", "app")
            try:
                compose("restart", "redis", "chromadb")
                compose("start", "--wait", "redis", "chromadb")
            finally:
                compose("start", "--wait", "app")
            assert login(1)
        else:
            stop("ch")
            query(h[0], status=503)
            start("ch")
            stop("app")
            start("app", OLLAMA_BASE_URL="http://127.0.0.1:" + str(port()))
            query(h[0], q + " Now.", 502)
            stop("app")
            start("app")
        query(expired, status=401)
        query(revoked, status=401)
        for i in range(2):
            assert query(h[i])[1]["cache_hit"]
            ms, v = query(h[i], q + " Again.")
            assert {s["source"] for s in v["sources"]} == {users[i]["user_id"] + ".csv"}
            assert not v["cache_hit"] and nums[1 - i] not in v["answer"]
            print("restart miss", ms, nums[i] in v["answer"])
        assert c.get("/logs", headers=h[1]).status_code == 403
    finally:
        c.close()
        for n in list(procs):
            stop(n)
        if stack or (d / "app").exists():
            logs = (
                compose("logs", "--no-log-prefix", "app")
                if stack
                else (d / "app").read_text(errors="ignore")
            )
            assert all(u["password"] not in logs for u in users)
            if "h" in locals():
                assert all(t["Authorization"][7:] not in logs for t in h)
            for line in logs.splitlines():
                if line.startswith("{") and ("stage_embed" in line):
                    print({k: v for k, v in json.loads(line).items() if k.startswith("stage_")})


def verify_documents():
    """Run synthetic OCR-to-answer checks on a dedicated loopback stack."""
    from scripts.evaluate_extraction import fixtures, image, pdf

    port_number = verify_stack("rag03")
    users = [
        dict(user_id="radio" + secrets.token_hex(5), password=secrets.token_urlsafe(24))
        for _ in range(2)
    ]
    ids = json.loads(identity("provision", users))
    c = httpx.Client(base_url=f"http://127.0.0.1:{port_number}", timeout=120, trust_env=False)
    h = [
        {"Authorization": "Bearer " + c.post("/auth/login", json=u).json()["access_token"]}
        for u in users
    ]

    def upload(i, name, data):
        t = time.monotonic()
        r = c.post(
            "/upload-doc",
            headers=h[i],
            files={"file": (name, data)},
            data={"file_type": name.split(".")[-1]},
        )
        assert r.status_code == 201, (name, r.status_code, r.json().get("error_code"))
        x = r.json()
        assert x["user_id"] == ids[i]["tenant_id"]
        if name == "scan_table.pdf":
            assert x["extraction_status"] == "partial"
        if name == "mixed.pdf":
            assert x["page_count"] == 2
        print(
            name,
            x["page_count"],
            x["chunks_stored"],
            x["extraction_status"],
            x["duplicate"],
            round(time.monotonic() - t, 2),
            flush=True,
        )
        return x

    q = {
        "query": "According to my file, what is the numeric emergency radio channel? Reply with only the number."
    }
    assert c.post("/query", json=q).status_code == 401
    assert (
        c.post("/query", json=q, headers={**h[0], "X-Tenant-Id": ids[1]["tenant_id"]}).status_code
        == 403
    )
    nums = ["731", "482"]
    for i, num in enumerate(nums):
        data = pdf(
            [
                image(
                    [
                        (50, 700, f"The emergency radio channel is {num} at ridge base."),
                        (50, 660, "Routine supplies arrive every Tuesday."),
                    ]
                )
            ]
        )
        name = f"manual{i}.pdf"
        a = upload(i, name, data)
        for hit in [False, True]:
            x = c.post("/query", headers=h[i], json=q)
            assert x.status_code == 200, x.status_code
            v = x.json()
            print(
                i,
                v["cache_hit"],
                num in v["answer"],
                nums[1 - i] in v["answer"],
                [s["source"] for s in v["sources"]],
                flush=True,
            )
            assert (
                num in v["answer"]
                and v["cache_hit"] == hit
                and nums[1 - i] not in v["answer"]
                and {s["source"] for s in v["sources"]} == {name}
            )
            if not hit:
                repeat = upload(i, "alias.pdf", data)
                assert repeat["duplicate"] and repeat["document_id"] == a["document_id"]
    docs = {n: d for n, d, _, _ in fixtures("dev")}
    for n in ["native", "mixed", "bordered", "borderless", "technical", "scan_table", "image"]:
        a = upload(0, n + (".png" if n == "image" else ".pdf"), docs[n])
    assert upload(1, "other.png", docs["image"])["document_id"] != a["document_id"]
    upload(0, "manual.jpeg", image([(50, 700, "Radio station 731 is available today.")], "JPEG"))
    upload(0, "manual.csv", b"manual\nRadio channel 731 for emergencies.")
    assert not c.post("/query", headers=h[0], json=q).json()["cache_hit"]
    c.close()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--redis-port", type=int)
    mode.add_argument("--compose", action="store_true", help="Restart isolated test services")
    mode.add_argument("--documents", action="store_true", help="Exercise a dedicated rag03 stack")
    args = parser.parse_args()
    if args.documents:
        verify_documents()
        print("Document runtime checks passed")
        sys.exit(0)
    with tempfile.TemporaryDirectory() as directory:
        verify(Path(directory), args.redis_port)
    print("Runtime checks passed")
