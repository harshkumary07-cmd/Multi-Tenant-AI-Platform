"""Offline ASGI smoke benchmark with real MiniLM, ephemeral Chroma and a fake cache."""

import logging
import os
import secrets
from fnmatch import fnmatchcase
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch


class MemoryCache:
    """Only the Redis commands needed here. No expiry or network."""

    def __init__(self):
        self.values = {}

    def get(self, key):
        return self.values.get(key)

    def setex(self, key, ttl, value):
        self.values[key] = value

    def scan(self, cursor, match, count):
        return 0, [k for k in self.values if fnmatchcase(k, match)]

    def delete(self, *keys):
        for key in keys:
            del self.values[key]


def main(directory):
    os.environ["AUTH_DATABASE_PATH"] = os.path.join(directory, "auth.sqlite3")
    os.environ.update(
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        APP_ENV="development",
        LLM_PROVIDER="local",
        LLM_API_KEY="changeme",
        LLM_MODEL_NAME="local",
        LOG_LEVEL="ERROR",
        CHROMA_COLLECTION_NAME="smoke",
        EMBEDDING_MODEL_NAME="all-MiniLM-L6-v2",
        RETRIEVAL_TOP_K="5",
        RETRIEVAL_CONFIDENCE_THRESHOLD="0.25",
        CHUNK_SIZE_TOKENS="512",
        CHUNK_OVERLAP_TOKENS="50",
    )
    import chromadb
    import torch
    from chromadb.config import Settings
    from fastapi.testclient import TestClient

    from app.config import dependencies
    from app.vectorstore.client import get_or_create_collection
    from main import app

    torch.set_num_threads(2)
    db = chromadb.EphemeralClient(settings=Settings(anonymized_telemetry=False))
    cache = MemoryCache()
    with (
        patch("main.initialise_chroma", return_value=get_or_create_collection(db, "auth_v2_smoke")),
        patch.object(dependencies, "get_chroma_client", return_value=db),
        patch("main.initialise_redis", return_value=cache),
        patch.object(dependencies, "get_redis_client", return_value=cache),
        TestClient(app) as client,
    ):
        client.get("/health").raise_for_status()
        identities = {}
        for tenant, channel in [("ridge", "seven"), ("island", "three")]:
            password = secrets.token_urlsafe(24)
            app.state.auth.provision(tenant, password)
            login = client.post("/auth/login", json={"user_id": tenant, "password": password})
            login.raise_for_status()
            headers = {"Authorization": "Bearer " + login.json()["access_token"]}
            identities[tenant] = headers
            start = perf_counter()
            response = client.post(
                "/upload-doc",
                headers=headers,
                data={"file_type": "csv"},
                files={
                    "file": (
                        tenant + ".csv",
                        f"manual\nField radios use channel {channel} for routine calls.\n",
                    )
                },
            )
            response.raise_for_status()
            print(tenant, "upload ms", round(1000 * (perf_counter() - start), 3))
        samples = {False: [], True: []}
        for i in range(50):
            query = f"According to my file, which channel handles routine radio calls? Check {i}"
            for tenant in ("ridge", "island"):
                for hit in samples:
                    start = perf_counter()
                    response = client.post(
                        "/query", headers=identities[tenant], json={"query": query}
                    )
                    samples[hit].append(1000 * (perf_counter() - start))
                    response.raise_for_status()
                    body = response.json()
                    if (
                        body["cache_hit"] is not hit
                        or body["route"] != "RETRIEVE"
                        or [s["source"] for s in body["sources"]] != [tenant + ".csv"]
                    ):
                        raise RuntimeError("Unexpected cache status, route or tenant source")
        for hit, values in samples.items():
            values.sort()
            print(
                "hit",
                hit,
                "n",
                len(values),
                "p50/p95 ms",
                round(values[49], 3),
                round(values[94], 3),
            )


def verify_hybrid(directory, port):
    """Opt-in host smoke. Real dedicated Redis and local Ollama, ephemeral Chroma."""
    os.environ.update(
        APP_ENV="development",
        AUTH_DATABASE_PATH=os.path.join(directory, "identity.db"),
        AUTH_REGISTRATION_ENABLED="false",
        SEARCH_MODE="hybrid",
        CHUNK_STRATEGY="structure",
        SEARCH_DEPTH="20",
        RRF_K="10",
        SEARCH_FLOOR="0.25",
        EVIDENCE_COVERAGE="0",
        PASSAGE_TOKENS="128",
        PASSAGE_OVERLAP="12",
        LOCAL_RERANKER="",
        RERANK_MINIMUM="0",
        REDIS_HOST="127.0.0.1",
        REDIS_PORT=str(port),
        CHROMA_COLLECTION_NAME="smoke",
        LLM_PROVIDER="ollama",
        LLM_MODEL_NAME="tinyllama:latest",
        LLM_TIMEOUT_SECONDS="100",
        OLLAMA_BASE_URL="http://127.0.0.1:11434",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        LOG_LEVEL="ERROR",
        EMBEDDING_MODEL_NAME="all-MiniLM-L6-v2",
    )
    import chromadb
    import redis
    import torch
    from chromadb.config import Settings
    from fastapi.testclient import TestClient

    from app.config import dependencies
    from app.services.llm_service import OllamaProvider
    from app.vectorstore.client import get_or_create_collection
    from main import app
    from scripts.evaluate_extraction import fixtures, pdf

    generate = OllamaProvider.generate
    durations = []

    def timed(provider, messages):
        start = perf_counter()
        result = generate(provider, messages)
        durations.append(round(1000 * (perf_counter() - start), 2))
        return result

    torch.set_num_threads(2)
    cache = redis.Redis(host="127.0.0.1", port=port, socket_timeout=3)
    if not cache.ping() or cache.dbsize():
        raise RuntimeError("Supply an empty isolated Redis")
    db = chromadb.EphemeralClient(settings=Settings(anonymized_telemetry=False))
    with (
        patch("main.initialise_chroma", return_value=get_or_create_collection(db, "auth_v2_smoke")),
        patch.object(dependencies, "get_chroma_client", return_value=db),
        TestClient(app) as client,
    ):

        def upload(headers, name, data):
            response = client.post(
                "/upload-doc",
                headers=headers,
                data={"file_type": "pdf"},
                files={"file": (name, data)},
            )
            response.raise_for_status()
            return response.json()

        def ask(h, q):
            response = client.post(
                "/query", headers=h, json={"query": "According to my file, " + q}
            )
            response.raise_for_status()
            v = response.json()
            assert v["route"] == "RETRIEVE"
            return v

        assert client.post("/query", json={"query": "channel?"}).status_code == 401
        channel = "what is the emergency radio channel? Reply with only the number."
        for user, num, foreign in [("island", "482", "731"), ("ridge", "731", "482")]:
            pw = secrets.token_urlsafe(24)
            app.state.auth.provision(user, pw)
            token = client.post("/auth/login", json={"user_id": user, "password": pw}).json()[
                "access_token"
            ]
            h = {"Authorization": "Bearer " + token}
            data = pdf(
                [
                    [
                        (40, 700, f"The emergency radio channel is {num} at base."),
                        (40, 600, "Inspect the antenna every Tuesday."),
                    ]
                ]
            )
            upload(h, user + ".pdf", data)
            v = ask(h, channel)
            assert {s["source"] for s in v["sources"]} == {user + ".pdf"}
            assert not v["cache_hit"] and foreign not in (v["answer"] or "")
            print(
                user,
                "generated contains channel",
                num in (v["answer"] or ""),
                v["latency_ms"],
                flush=True,
            )
            assert upload(h, "copy.pdf", data)["duplicate"]
            hits = []
            for _ in range(30):
                start = perf_counter()
                assert ask(h, channel)["cache_hit"]
                hits.append(round(1000 * (perf_counter() - start), 2))
            print("30 hits ms", sorted(hits)[14], sorted(hits)[28])
        table = next(d for name, d, _, _ in fixtures("dev") if name == "bordered")
        upload(h, "ledger.pdf", table)
        assert not ask(h, channel)["cache_hit"]
        for q, expected in [
            ("which day should the antenna be checked?", ["Tuesday"]),
            ("what is the balance of item 007?", ["24.50"]),
            ("which radio channel and antenna inspection day?", ["731", "Tuesday"]),
            ("what is the balance for missing item BK-999?", []),
        ]:
            v = ask(h, q)
            print(
                q,
                v["chunks_used"],
                [s["source"] for s in v["sources"]],
                v["latency_ms"],
                [x in (v["answer"] or "") for x in expected],
                flush=True,
            )
            if not expected:
                assert v["answer"] is None and not v["sources"]
        assert cache.info("stats")["keyspace_hits"] >= 60
        assert ask(h, channel)["cache_hit"]
        app.state.auth.settings.RRF_K = 60
        assert not ask(h, channel)["cache_hit"]
        print("Configuration and content changes caused cache misses")
        misses = []
        with patch.object(OllamaProvider, "generate", timed):
            for i in range(30):
                start = perf_counter()
                reply = ask(h, channel + f" Request {i}.")
                assert not reply["cache_hit"] and reply["chunks_used"]
                misses.append(round(1000 * (perf_counter() - start), 2))
        assert len(durations) == 30
        print(
            "30 warm misses ms",
            sorted(misses)[14],
            sorted(misses)[28],
            "generation",
            sorted(durations)[14],
            sorted(durations)[28],
        )


if __name__ == "__main__":
    logging.disable(logging.INFO)
    with TemporaryDirectory() as directory:
        if os.environ.get("HYBRID_REDIS_PORT"):
            verify_hybrid(directory, int(os.environ["HYBRID_REDIS_PORT"]))
        else:
            main(directory)
