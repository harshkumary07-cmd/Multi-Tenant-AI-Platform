"""Controlled failures on the dedicated synthetic load project only."""

import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

from scripts.load_atlas import APP, QUESTION, account, check, upload


def main():
    check()
    c = account()

    def ask():
        return c.post("/query", json={"mode": "document", "query": QUESTION, "local_only": True})

    def available():
        for _ in range(60):
            try:
                if c.get("/ready").json()["status"] == "ready":
                    return
            except Exception:
                pass
            time.sleep(1)
        raise RuntimeError("Readiness did not recover")

    with socket.create_connection(("127.0.0.1", 18473), timeout=3) as sock:
        sock.sendall(
            (
                "POST /upload-doc HTTP/1.1\r\nHost: localhost\r\nAuthorization: "
                + c.headers["Authorization"]
                + "\r\nContent-Type: multipart/form-data; boundary=demo\r\nContent-Length: 2000000\r\n\r\n--demo\r\n"
            ).encode()
        )
    time.sleep(0.5)
    assert c.get("/documents").json() == []
    invalid = c.post(
        "/upload-doc", files={"file": ("invalid.pdf", b"invalid")}, data={"file_type": "pdf"}
    )
    assert invalid.status_code in (400, 415, 422)
    upload(c, 18).raise_for_status()
    assert "18 V" in ask().json()["answer"]
    for service, expected in (("redis", "degraded"), ("chromadb", "unavailable")):
        container = APP.replace("-app-", "-" + service + "-")
        subprocess.run(["docker", "stop", container], check=True)
        try:
            t = time.perf_counter()
            assert c.get("/ready").json()["status"] == expected
            r = ask()
            print(service, expected, r.status_code, round(time.perf_counter() - t, 3), "s")
            if service == "redis":
                assert "18 V" in r.json()["answer"] and not r.json()["cache_hit"]
            else:
                assert r.status_code == 503
        finally:
            subprocess.run(["docker", "start", container], check=True)
        available()
        assert "18 V" in ask().json()["answer"]
    time.sleep(.2)
    before = c.get("/analytics").json()["requests"]
    subprocess.run(["docker", "restart", APP], check=True)
    available()
    assert c.get("/analytics").json()["requests"] >= before
    doc = c.get("/documents").json()[0]["document_id"]
    with ThreadPoolExecutor(2) as pool:
        pending = pool.submit(ask)
        c.delete("/documents", params={"document_id": doc}).raise_for_status()
        pending.result().raise_for_status()
    assert not ask().json()["answer"]
    assert c.post("/auth/logout").status_code == 204
    print("interrupted/invalid upload, restart, overlap and post-delete checks passed")


if __name__ == "__main__":
    main()
