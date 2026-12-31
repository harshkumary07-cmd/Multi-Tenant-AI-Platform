"""Run only against a dedicated rag06 test stack. Temporarily stops its Redis."""

import json
import secrets
import time

import httpx

from scripts.verify_runtime import compose, identity, verify_stack


def verify():
    if not __debug__:
        raise RuntimeError("Assertions required")
    port = verify_stack("rag06")
    env = json.loads(compose("config", "--format", "json"))["services"]["app"]["environment"]
    assert (
        env["ORCHESTRATION"] == "true"
        and env["CLOUD_ENABLED"] == "false"
        and env["LOCAL_REQUESTS"] == "2"
    )
    users = [
        dict(user_id="check" + secrets.token_hex(6), password=secrets.token_urlsafe(24))
        for _ in range(2)
    ]
    owners = json.loads(identity("provision", users))
    client = httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=100)
    headers = [
        {"Authorization": "Bearer " + client.post("/auth/login", json=u).json()["access_token"]}
        for u in users
    ]
    q = "What is Solar voltage?"
    assert client.post("/query", json={"query": q}).status_code == 401
    assert (
        client.post(
            "/query",
            headers={**headers[0], "X-Tenant-Id": owners[1]["tenant_id"]},
            json={"query": q},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/query", headers=headers[0], json={"query": q, "provider": "openai"}
        ).status_code
        == 422
    )

    def ask(i, text=q, mode="auto", status=200):
        start = time.monotonic()
        r = client.post(
            "/query", headers=headers[i], json={"query": text, "mode": mode, "local_only": True}
        )
        assert r.status_code == status, (r.status_code, r.json().get("error_code"))
        x = r.json()
        if status != 200:
            print(status, x["error_code"])
            return x
        e = x["execution"]
        print(
            i,
            mode,
            x["answer_status"],
            x["cache_hit"],
            e["path"],
            e["provider"],
            e["fallback"],
            e["usage_source"],
            x["token_usage"],
            round((time.monotonic() - start) * 1000),
            flush=True,
        )
        assert e["provider"] in (None, "ollama") and e["estimated_usd"] is None
        return x

    def upload(i, value):
        r = client.post(
            "/upload-doc",
            headers=headers[i],
            files={"file": ("manual.csv", f"unit,voltage,weight\nSolar,{value} V,4 kg".encode())},
            data={"file_type": "csv"},
        )
        assert r.status_code == 201, r.status_code
        return r.json()["document_id"]

    assert ask(0)["answer"] is None and ask(0)["cache_hit"]
    for i, value in enumerate([18, 72]):
        doc = upload(i, value)
        r = ask(i)
        assert r["answer"] == f"Solar / voltage: {value} V [E1]" and not r["cache_hit"]
        assert r["citations"][0]["doc_id"] == doc and ask(i)["cache_hit"]
    assert ask(0, "What is gravity?", "document")["answer"] is None
    general = ask(0, "Explain gravity in one short sentence.", "general")
    assert general["answer_status"] == "general" and general["answer"] and not general["citations"]
    assert general["execution"]["revision"] and general["token_usage"]["completion_tokens"] > 0
    summary = ask(0, "Summarize Solar", "document")
    assert (
        summary["answer_status"] == "partial"
        and summary["citations"]
        and "18 V" in summary["answer"]
    )
    assert ask(0, "Describe gravity", "general", 429)["error_code"] == "INFERENCE_QUOTA"
    assert ask(0, "Solar summary")["execution"]["fallback"] == "quota"
    compose("stop", "redis")
    try:
        assert not ask(1)["cache_hit"]
        assert ask(1, "Solar weight?")["answer"] == "Solar / weight: 4 kg [E1]"
    finally:
        compose("start", "--wait", "redis")
    assert not ask(1, "Solar weight?")["cache_hit"]
    assert ask(1, "Solar weight?")["cache_hit"]
    client.close()
    print("Runtime checks passed")


if __name__ == "__main__":
    verify()
