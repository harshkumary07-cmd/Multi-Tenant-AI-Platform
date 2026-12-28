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


if __name__ == "__main__":
    logging.disable(logging.INFO)
    with TemporaryDirectory() as directory:
        main(directory)
