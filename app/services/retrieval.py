"""Tenant-local lexical scoring, rank fusion and evidence selection."""

import hashlib
import json
import logging
import math
import re
import threading
from collections import Counter
from functools import lru_cache
from pathlib import Path
from time import perf_counter
from typing import Any

from app.config.settings import Settings
from app.models.chunk import ChunkResult
from app.models.exceptions import VectorStoreError
from app.rag import grounding
from app.repositories.chroma_repository import ChromaRepository
from app.runtime import remaining

_STOP = set(
    "what who when which how where the is a an of in and or to at do does for on are from with my me please according file tell about by can be it".split()
)
_RERANK_LOCK = threading.Lock()
_REVISION = "233902d25c440f23af6f7d6e94d2946bac0bee0a"
# SHA-256 of concatenated binary SHA-256 digests in sorted filename order.
_MANIFEST = "b1608e3af556bdae8d716a1a206d930a4468e4a20a5c84347b88580e1b61990a"


def fingerprint(s: Settings) -> str:
    keys = (
        "ANSWER_MODE",
        "CHUNK_STRATEGY",
        "PASSAGE_TOKENS",
        "PASSAGE_OVERLAP",
        "SEARCH_FLOOR",
        "SEARCH_MODE",
        "SEARCH_DEPTH",
        "RRF_K",
        "EVIDENCE_COVERAGE",
        "LOCAL_RERANKER",
        "RERANK_MINIMUM",
        "RETRIEVAL_TOP_K",
        "RETRIEVAL_CONFIDENCE_THRESHOLD",
        "EMBEDDING_MODEL_NAME",
        "CHUNK_SIZE_TOKENS",
        "CHUNK_OVERLAP_TOKENS",
        "LLM_PROVIDER",
        "LLM_MODEL_NAME",
        "OLLAMA_BASE_URL",
        "CHROMA_COLLECTION_NAME",
        "CHROMA_HOST",
        "CHROMA_PORT",
    )
    payload = json.dumps([getattr(s, k) for k in keys])
    return hashlib.sha256(
        (
            "retrieval-v2:router-v1:context-2000:ground-v1:schema2:verify2:seed37:temp0:ctx2048:out256:"
            + grounding.INSTRUCTIONS
            + _REVISION
            + payload
        ).encode()
    ).hexdigest()


def terms(text: str) -> list[str]:
    return [
        x
        for x in re.findall(r"-?\$?\w+(?:[./-]\w+)*(?:\+\+|#)?", text.casefold())
        if x not in _STOP
    ]


def bm25(query: str, rows: list[ChunkResult], depth: int) -> list[ChunkResult]:
    words = set(terms(query))
    if not words or not rows:
        return []
    counts = [Counter(terms(row.text)) for row in rows]
    avg = sum(c.total() for c in counts) / len(rows) or 1
    df = Counter(t for c in counts for t in c if t in words)
    scores = []
    for c, row in zip(counts, rows, strict=True):
        norm = 1.2 * (0.25 + 0.75 * c.total() / avg)
        score = sum(
            math.log1p((len(rows) - df[t] + 0.5) / (df[t] + 0.5)) * 2.2 * c[t] / (c[t] + norm)
            for t in sorted(words.intersection(c))
        )
        if score:
            scores.append((score, row))
    return [row for _, row in sorted(scores, key=lambda x: (-x[0], x[1].chunk_id))[:depth]]


def fuse(lists: list[list[ChunkResult]], k: int) -> list[tuple[ChunkResult, float]]:
    scores: dict[str, float] = {}
    rows: dict[str, ChunkResult] = {}
    for ranking in lists:
        seen = set()
        for r in ranking:
            if r.chunk_id in seen:
                continue
            seen.add(r.chunk_id)
            rows.setdefault(r.chunk_id, r)
            scores[r.chunk_id] = scores.get(r.chunk_id, 0.0) + 1 / (k + len(seen))
    return [(rows[key], scores[key]) for key in sorted(rows, key=lambda key: (-scores[key], key))]


@lru_cache(maxsize=1)
def _encoder(path: str) -> Any:
    from sentence_transformers import CrossEncoder

    root = Path(path).resolve()
    names = sorted(
        [
            "config.json",
            "model.safetensors",
            "special_tokens_map.json",
            "tokenizer.json",
            "tokenizer_config.json",
            "vocab.txt",
        ]
    )
    if sorted(f.name for f in root.iterdir()) != names:
        raise ValueError("Expected the approved six-file snapshot")
    manifest = hashlib.sha256()
    for name in names:
        with (root / name).open("rb") as stream:
            manifest.update(hashlib.file_digest(stream, "sha256").digest())
    if manifest.hexdigest() != _MANIFEST:
        raise ValueError("Unexpected reranker revision")
    return CrossEncoder(
        str(root),
        trust_remote_code=False,
        device="cpu",
        max_length=512,
        local_files_only=True,
        automodel_args={"use_safetensors": True},
    )


def rerank(
    query: str,
    rows: list[ChunkResult],
    path: str,
    minimum: float = 0.0,
    diagnostics: dict[str, float] | None = None,
) -> list[ChunkResult]:
    if minimum and not path:
        raise VectorStoreError("Required reranker unavailable")
    if not path or not rows:
        return rows
    try:
        with _RERANK_LOCK:
            model = _encoder(path)
            head = rows[:10]
            if any(
                len(model.tokenizer(query, r.text, truncation=False)["input_ids"])
                > min(512, model.tokenizer.model_max_length)
                for r in head
            ):
                raise ValueError("Pair exceeds model window")
            import torch

            scores = model.predict(
                [(query, r.text) for r in head],
                batch_size=4,
                show_progress_bar=False,
                activation_fct=torch.nn.Sigmoid(),
            )
            if not all(math.isfinite(float(x)) for x in scores):
                raise ValueError("Invalid prediction")
            best = float(max(scores))
            if diagnostics is not None:
                diagnostics["best"] = best
            if best < minimum:
                return []
            return [
                r for _, r in sorted(zip(scores, head, strict=True), key=lambda x: -float(x[0]))
            ] + rows[10:]
    except Exception as exc:
        if minimum:
            raise VectorStoreError("Required reranker unavailable") from exc
        if diagnostics is not None:
            diagnostics["degraded"] = 1.0
        logging.getLogger(__name__).warning("Reranker unavailable, preserving retrieval order")
        return rows


def select(query: str, rows: list[ChunkResult], limit: int, coverage: float) -> list[ChunkResult]:
    words = set(terms(query))
    if not words:
        return []
    required = {t for t in words if any(c.isdigit() for c in t)}
    tokens = [set(terms(r.text)) for r in rows]
    present = set().union(*tokens[:limit])
    if coverage and (len(words & present) / len(words) < coverage or not required <= present):
        return []
    chosen = []
    seen: list[set[str]] = []
    for row, t in zip(rows, tokens, strict=True):
        if not t or any(
            len(t & old) / len(t | old) >= 0.94
            and {v for v in t ^ old if any(c.isdigit() for c in v)} == set()
            for old in seen
        ):
            continue
        chosen.append(row)
        seen.append(t)
        if len(chosen) == limit:
            break
    return chosen


def retrieve(
    repo: ChromaRepository,
    tenant: str,
    query: str,
    vector: list[float],
    s: Settings,
    limit: int,
    timings: dict[str, float] | None = None,
) -> list[ChunkResult]:
    last = perf_counter()

    def lap(key: str) -> None:
        nonlocal last
        now = perf_counter()
        if timings is not None:
            timings[key] = (now - last) * 1000
        last = now

    depth = max(limit, s.SEARCH_DEPTH)
    if s.SEARCH_MODE == "legacy":
        return repo.search_chunks(tenant, vector, limit)
    if s.EMBEDDING_MODEL_NAME != "all-MiniLM-L6-v2":
        raise VectorStoreError("Unsupported retrieval model")
    dense = [] if s.SEARCH_MODE == "bm25" else repo.search_chunks(tenant, vector, depth)
    lap("dense")
    rankings = [dense]
    if s.SEARCH_MODE in ("bm25", "hybrid"):
        snapshot = repo.lexical_snapshot(tenant, vector, s.EMBEDDING_MODEL_NAME)
        lap("snapshot")
        rankings.append(bm25(query, snapshot, depth))
        lap("bm25")
    rows = [r for r, _ in fuse(rankings, s.RRF_K)]
    lap("fusion")
    remaining(60)
    rows = rerank(query, rows, s.LOCAL_RERANKER, s.RERANK_MINIMUM, timings)
    remaining(60)
    lap("rerank")
    if s.SEARCH_FLOOR > 0:
        identifiers = {
            t for t in terms(query) if any(c.isdigit() for c in t) and any(c.isalpha() for c in t)
        }
        rows = [
            r for r in rows if r.score >= s.SEARCH_FLOOR or identifiers.intersection(terms(r.text))
        ]
        if identifiers and not identifiers <= set().union(
            *(set(terms(r.text)) for r in rows[:limit])
        ):
            rows = []
    filtered = select(query, rows, limit, s.EVIDENCE_COVERAGE)
    lap("filter")
    return filtered
