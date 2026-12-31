"""Offline source-span ablation. One ephemeral Chroma collection per split and chunker."""

import argparse
import json
import logging
import math
import os
from pathlib import Path
from statistics import mean
from time import perf_counter as clock
from uuid import uuid4

from app.config.settings import Settings
from app.models.chunk import Chunk
from app.repositories.chroma_repository import ChromaRepository
from app.services.chunking_service import chunk_text, passages
from app.services.embedding_service import (
    embed_chunks,
    embed_single,
    get_embedding_model,
    initialise_embedding_model,
)
from app.services.retrieval import retrieve


def corpus(split):
    from app.rag.parsers.pdf_parser import extract
    from scripts.evaluate_extraction import image, pdf

    lines = (
        Path(__file__)
        .with_name("retrieval_cases.txt")
        .read_text()
        .split("[" + split + "]\n")[1]
        .split("\n[")[0]
        .strip()
        .splitlines()
    )
    docs = {}
    cases = []
    for i, line in enumerate(lines):
        kind, a, b, qa, qb, both, absent = line.split("|")
        doc = f"d{i}"
        tenant = "alpha" if i < 5 else "beta"
        units = [a, b]
        if kind == "table":
            rows = ['["Reference", "Item", "Amount"]', a]
            rows.extend(
                json.dumps([f"ZZ-{n:03}", f"packing lot {n}", f"${n}.00"]) for n in range(32)
            )
            units = ["\n".join([*rows, b])]
        elif kind in ("ocr", "native"):
            page = [(35, 690, a), (35, 650, b)]
            result = extract(
                pdf([image(page) if kind == "ocr" else page]), "pdf", Settings(_env_file=None)
            )
            units = [e.text for e in result.pages[0].elements]
        elif kind in ("technical", "manual"):
            units = [
                "Installation notes. "
                + ("Record inspections and keep the maintenance log dry. " * 13)
                + a,
                "Operating instructions. " + b,
            ]
        docs[doc] = (tenant, kind, units)
        cases.extend(
            [
                (tenant, doc, c, q, refs)
                for c, q, refs in [
                    ("identifier" if kind == "technical" else "direct", qa, [a]),
                    ("table" if kind == "table" else "paraphrase", qb, [b]),
                    ("multi", both, [a, b]),
                    ("absent" if i % 3 == 0 else "hard", absent, []),
                ]
            ]
        )
    for owner in ("alpha", "beta"):
        cases.append((owner, "", "ambiguous", "Which one was it?", []))
    return docs, cases


def score(doc, refs, hits, k):
    if not refs:
        return {"negative_accept": int(bool(hits[:k]))}
    first = []
    gains = []
    found = set()
    for i, r in enumerate(hits[:k], 1):
        new = {v for v in refs if r.doc_id == doc and v in r.text} - found
        if new:
            first.append(i)
        gains.extend([i] * len(new))
        found.update(new)

    def dcg(ranks):
        return sum(1 / math.log2(1 + i) for i in ranks)

    return dict(
        recall=len(found) / len(refs),
        precision=len(first) / k,
        hit=int(bool(first)),
        rr=1 / first[0] if first else 0,
        ndcg=dcg(gains) / len(refs),
        complete=int(len(found) == len(refs)),
        coverage=int(bool(hits)),
        reject=int(not hits),
    )


def summary(rows):
    return {
        key: round(mean(r[key] for r in rows if key in r), 4) for key in sorted(set().union(*rows))
    }


def dist(values):
    return [round(sorted(values)[math.ceil(len(values) * p) - 1], 3) for p in (0.5, 0.95)]


def run(split):
    from time import process_time

    import chromadb
    import torch

    cpu = process_time()
    from chromadb.config import Settings as ChromaSettings

    torch.set_num_threads(2)
    initialise_embedding_model("all-MiniLM-L6-v2")
    model = get_embedding_model()
    client = chromadb.EphemeralClient(settings=ChromaSettings(anonymized_telemetry=False))
    docs, cases = corpus(split)
    vectors = []
    times = []
    for _, _, _, q, _ in cases:
        start = clock()
        vectors.append(embed_single(q))
        times.append(1000 * (clock() - start))
    print(
        json.dumps(dict(split=split, docs=len(docs), queries=len(cases), embed_ms=dist(times))),
        flush=True,
    )
    path = os.environ.get("BENCH_RERANKER", "")
    if path:
        from app.services.retrieval import _encoder

        start = clock()
        _encoder(path)
        print(json.dumps(dict(cold_ms=round(1000 * (clock() - start), 2))), flush=True)
    for strategy in ["fixed", "token", "structure"]:
        s = Settings(
            _env_file=None,
            CHUNK_STRATEGY=strategy,
            PASSAGE_TOKENS=128,
            PASSAGE_OVERLAP=12,
            EMBEDDING_MODEL_NAME="all-MiniLM-L6-v2",
            LOCAL_RERANKER="",
            RERANK_MINIMUM=0,
        )
        col = client.create_collection("bench" + uuid4().hex, metadata={"hnsw:space": "cosine"})
        repo = ChromaRepository(col)
        start = clock()
        for doc, (tenant, kind, units) in docs.items():
            parts = []
            for u in units:
                if strategy == "fixed":
                    parts.extend(
                        c.text for c in chunk_text(u, doc, tenant, doc, 512, 50, min_length=1)
                    )
                else:
                    parts.extend(passages(u, kind, s, model))
            chunks = [Chunk(f"{doc}_{j}", doc, tenant, doc, j, x) for j, x in enumerate(parts)]
            embed_chunks(chunks, 100)
            repo.add_chunks(tenant, doc, chunks)
        print(
            json.dumps(
                dict(
                    strategy=strategy,
                    index_ms=round((clock() - start) * 1000, 2),
                    chunks=col.count(),
                )
            ),
            flush=True,
        )
        runs = [("legacy", 10, 10, 0)]
        if strategy == "structure":
            runs += [
                ("bm25", 10, 10, 0),
                ("hybrid", 10, 10, 0),
                ("hybrid", 20, 60, 0),
                ("hybrid", 20, 10, 0),
            ]
            runs += [(m, 20, 10, c) for m in ("hybrid", "dense") for c in (0.4, 0.6, 0.75)]
            runs += [("floor", 20, 10, c) for c in (0.25, 0.35, 0.45)]
            if path:
                runs.append(("cross", 20, 10, 0))
        for mode, depth, rrf, cov in runs:
            config = s.model_copy(
                update=dict(
                    LOCAL_RERANKER=path if mode == "cross" else "",
                    SEARCH_FLOOR=cov if mode == "floor" else 0,
                    SEARCH_MODE="hybrid" if mode in ("cross", "floor") else mode,
                    SEARCH_DEPTH=depth,
                    RRF_K=rrf,
                    EVIDENCE_COVERAGE=0 if mode == "floor" else cov,
                )
            )
            metrics = {k: [] for k in [1, 3, 5, 10]}
            by = {}
            times = []
            samples = []
            for (tenant, doc, category, q, refs), vector in zip(cases, vectors, strict=True):
                timing = {}
                start = clock()
                hits = retrieve(repo, tenant, q, vector, config, 10, timing)
                if mode == "legacy":
                    hits = [r for r in hits if r.score >= 0.25]
                if mode == "cross":
                    assert "best" in timing
                elapsed = (clock() - start) * 1000
                from app.rag.context_assembler import assemble_context

                start = clock()
                if hits:
                    assemble_context(hits[:5], -1, preserve_order=True)
                timing["context"] = (clock() - start) * 1000
                assert all(docs[r.doc_id][0] == tenant for r in hits)
                for k, rows in metrics.items():
                    selected = hits[:k]
                    if cov and k != 10:
                        selected = retrieve(repo, tenant, q, vector, config, k)
                    row = score(doc, refs, selected, k)
                    row.update(
                        count=len(selected),
                        tokens=sum(
                            len(model.tokenizer(r.text, verbose=False).input_ids) for r in selected
                        ),
                    )
                    rows.append(row)
                    if k == 5:
                        by.setdefault(category, []).append(row)
                times.append(elapsed)
                samples.append(timing)
            if mode == "cross":
                for gate in (0.01, 0.05, 0.15, 0.3, 0.5, 0.75):
                    gated = {}
                    categories = {}
                    for k, rows in metrics.items():
                        final = []
                        for case, row, sample in zip(cases, rows, samples, strict=True):
                            if sample["best"] < gate:
                                row = dict(score(case[1], case[4], [], k), count=0, tokens=0)
                            final.append(row)
                            if k == 5:
                                categories.setdefault(case[2], []).append(row)
                        gated[k] = summary(final)
                    print(
                        json.dumps(
                            dict(
                                name=f"cross-{gate}",
                                ms=dist(times),
                                metrics=gated,
                                categories={c: summary(rows) for c, rows in categories.items()},
                            )
                        )
                    )
            print(
                json.dumps(
                    dict(
                        name=f"{strategy}-{mode}-{depth}-{rrf}-{cov}",
                        ms=dist(times),
                        stages={
                            key: dist([r[key] for r in samples]) for key in timing if key != "best"
                        },
                        metrics={k: summary(rows) for k, rows in metrics.items()},
                        categories={c: summary(rows) for c, rows in by.items()},
                    )
                ),
                flush=True,
            )

    print(json.dumps(dict(cpu_s=round(process_time() - cpu, 2))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("split", choices=["dev", "val", "test"])
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    logging.disable(logging.CRITICAL)
    run(parser.parse_args().split)
