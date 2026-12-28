"""Offline retrieval experiment. Run with python -m scripts.evaluate."""

import argparse
import logging
import math
import os
from statistics import mean
from time import perf_counter
from uuid import uuid4

from scripts.evaluation_data import FACTS, cases, documents, owner


def metrics(ranked, relevant, k):
    """Binary document gains at raw chunk ranks. Duplicate documents consume slots."""
    if k < 1 or not relevant:
        raise ValueError("Require positive k and nonempty judgments")
    seen = set()
    hits = []
    for i, doc in enumerate(ranked[:k], 1):
        if doc in relevant and doc not in seen:
            hits.append(i)
        seen.add(doc)
    ideal = sum(1 / math.log2(i + 1) for i in range(1, min(k, len(relevant)) + 1))
    return dict(
        recall=len(hits) / len(relevant),
        precision=len(hits) / k,
        rr=1 / hits[0] if hits else 0,
        hit=int(bool(hits)),
        ndcg=sum(1 / math.log2(i + 1) for i in hits) / ideal,
    )


def score(case, results, k):
    if not case.answerable:
        return {"negative_accept": int(bool(results[:k]))}
    relevant = {key.split(".")[0] for key in case.evidence}
    scores = metrics([r.doc_id for r in results], relevant, k)
    scores["complete"] = int(
        all(
            any(r.doc_id == key.split(".")[0] and FACTS[key] in r.text for r in results[:k])
            for key in case.evidence
        )
    )
    return scores


def summarize(rows):
    return {
        name: round(mean(row[name] for row in rows if name in row), 4)
        for name in sorted(set().union(*rows))
    }


def run(client, args, size, overlap):
    from app.repositories.chroma_repository import ChromaRepository
    from app.services.chunking_service import chunk_text
    from app.services.embedding_service import embed_chunks, embed_single
    from app.vectorstore.tenant import COSINE_DISTANCE

    collection = client.create_collection(
        "eval_" + uuid4().hex, metadata={"hnsw:space": COSINE_DISTANCE}
    )
    repo = ChromaRepository(collection)
    start = perf_counter()
    for doc, text in documents().items():
        chunks = chunk_text(text, doc, owner(doc), doc, size, overlap)
        embed_chunks(chunks, 100)
        repo.add_chunks(owner(doc), doc, chunks)
    print(
        size,
        overlap,
        "index_ms",
        round(1000 * (perf_counter() - start), 2),
        "chunks",
        collection.count(),
    )
    timings = []
    trials = cases(args.split)
    rankings = []
    for repeat in range(args.repeat):
        for case in trials:
            start = perf_counter()
            results = repo.search_chunks(case.tenant, embed_single(case.question), max(args.k))
            timings.append((perf_counter() - start) * 1000)
            if any(owner(r.doc_id) != case.tenant for r in results):
                raise RuntimeError(f"Tenant mismatch for {case.id}")
            if repeat == 0:
                rankings.append(results)
    timings.sort()
    print(
        "n",
        len(timings),
        "p50/p95 ms",
        *[round(timings[math.ceil(p * len(timings)) - 1], 3) for p in (0.5, 0.95)],
    )
    for threshold in (0.25, 0.35):
        for k in args.k:
            rows = [
                score(case, [r for r in results if r.is_above_threshold(threshold)], k)
                for case, results in zip(trials, rankings, strict=True)
            ]
            print(args.split, threshold, k, summarize(rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=["dev", "held"], default="dev")
    parser.add_argument("--k", nargs="+", type=int, default=[1, 3, 5, 10])
    parser.add_argument("--repeat", type=int, default=6)
    args = parser.parse_args()
    if min(args.k) < 1 or args.repeat < 1:
        parser.error("k and repeat must be positive")
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    import chromadb
    import torch
    from chromadb.config import Settings

    from app.services.embedding_service import initialise_embedding_model

    torch.set_num_threads(2)
    logging.basicConfig(level=logging.WARNING)
    initialise_embedding_model("all-MiniLM-L6-v2")
    client = chromadb.EphemeralClient(settings=Settings(anonymized_telemetry=False))
    for size, overlap in [(512, 50), (256, 50), (256, 0)]:
        run(client, args, size, overlap)


if __name__ == "__main__":
    main()
