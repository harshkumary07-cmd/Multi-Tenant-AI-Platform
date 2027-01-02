"""Offline field benchmark. Run at repository root with the development dependencies."""

import argparse
import json
import logging
import math
import os
import re
from collections import Counter
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

from scripts.atlas_field import build, digest
from scripts.evaluate_extraction import distance, image, norm, pdf

HASHES = {
    "dev": "0f8a065e20e5799b5904878c59bb546b8eca79b6e1d27076e508cfe11c3ba806",
    "final": "53118605074af235314059e0ccd53d03ebb336b34c2c4fbf12fa20e0b302b192",
}
PROFILES = {
    "default": ("fixed", "legacy"),
    "token": ("token", "legacy"),
    "structure": ("structure", "legacy"),
    "hybrid": ("fixed", "hybrid"),
    "rerank": ("fixed", "hybrid"),
}


def blob(kind, pages):
    if kind == "csv":
        return ("\n".join(",".join(r) for r in pages[0]) + "\n").encode()
    rendered = []
    for i, lines in enumerate(pages):
        items = [(24, 750 - 29 * j, v) for j, v in enumerate(lines)]
        rendered.append(image(items) if kind == "scan" or (kind == "mixed" and i) else items)
    return pdf(rendered)


def extraction(docs, s):
    from app.rag.parsers.csv_parser import parse_csv
    from app.rag.parsers.pdf_parser import parse_pdf

    stats = Counter()
    inputs = {}
    pages = {}
    for src, (kind, ref) in docs.items():
        b = blob(kind, ref)
        typ = "csv" if kind == "csv" else "pdf"
        parsed = None
        if typ == "pdf":
            parsed = parse_pdf(b, src + ".pdf", s, "pdf")
            actual = {p.number: norm(" ".join(e.text for e in p.elements)) for p in parsed.pages}
            stats["ocr"] += sum(p.method == "ocr" for p in parsed.pages)
            for i, lines in enumerate(ref, 1):
                gold = norm(" ".join(lines))
                got = actual.get(i, "")
                stats["pages"] += 1
                stats["present"] += bool(got)
                stats["ordered"] += norm(gold) == got
                for key, a, c in [("chars", gold, got), ("words", gold.split(), got.split())]:
                    stats[key] += len(a)
                    stats[key + "_edits"] += distance(a, c)

                def numbers(t):
                    return Counter(re.findall(r"\b\d+(?:\.\d+)?\b", t))

                stats["numbers"] += sum(numbers(gold).values())
                stats["recovered"] += sum((numbers(gold) & numbers(got)).values())
        else:
            text = parse_csv(b, src + ".csv")
            actual = {1: norm(text)}
            for row, line in zip(ref[0][1:], text.splitlines(), strict=True):
                for k, v in zip(ref[0][0], row, strict=True):
                    stats["cells"] += 1
                    stats["cell_exact"] += f"{k}: {v}" in line.split(" | ")
        pages[src] = actual
        inputs[src] = (b, typ, parsed)
    return stats, inputs, pages


def rank(refs, hits):
    if not refs:
        return dict(negative_accept=int(bool(hits)))
    order = list(dict.fromkeys(hits))[:5]
    ranks = [i for i, k in enumerate(order, 1) if k in refs]

    def gain(indices):
        return sum(1 / math.log2(i + 1) for i in indices)

    return dict(
        recall=len(ranks) / len(refs),
        precision=len(ranks) / 5,
        hit=int(bool(ranks)),
        mrr=1 / ranks[0] if ranks else 0,
        ndcg=gain(ranks) / gain(range(1, len(refs) + 1)),
        complete=int(len(ranks) == len(refs)),
    )


def score(case, result, ids, pages):
    q, kind, labels, _ = case
    expected = {(src, f"{e} / {attr}: {val}") for src, e, attr, val in labels}
    actual = set()
    out = Counter()
    for c in result.citations:
        src = ids[c.doc_id]
        out["citations"] += 1
        out["relevant"] += src in {r[0] for r in labels}
        key = (src, c.claim)
        actual.add(key)
        ok = (
            key in expected
            and norm(c.quote) in pages[src].get(c.page_number, "")
            and c.claim.split(": ", 1)[1] in c.quote
        )
        out["support"] += ok
        out["unsupported"] += not ok
    out["private"] += result.route == "RETRIEVE" and not result.execution.provider
    intent = {"multi": "multi", "ambiguous": "ambiguous"}.get(kind)
    if intent:
        out["intent_n"] += 1
        out["intent_ok"] += result.execution.intent == intent
    out["path"] += result.execution.path == (
        "extract" if expected else "clarify" if kind == "ambiguous" else "abstain"
    )
    if not expected:
        out["negative"] += 1
        out["abstain"] += not result.answer
        out["false"] += bool(result.answer)
    else:
        out["positive"] += 1
        out["required"] += len(expected)
        out["facts"] += len(expected & actual)
        out["refused"] += not result.answer
        out["partial"] += bool(actual & expected) and not expected <= actual
        exact = (
            expected == actual
            and not out["unsupported"]
            and result.answer_status == ("conflicting" if kind == "conflict" else "answered")
        )
        out["exact"] += exact
        if len(expected) > 1:
            out["multi"] += 1
            out["full"] += exact
        for src, e, k, value in labels:
            v, u = value.split(" ", 1)
            vals = [
                claim.partition(": ")[2].split(" ", 1)
                for name, claim in actual
                if name == src and claim.partition(": ")[0] == f"{e} / {k}"
            ]
            out["numeric"] += any(z[0] == v for z in vals)
            out["unit"] += any(len(z) == 2 and z[1] == u for z in vals)
    return out


class Cold:
    def get(self, *args):
        return None

    def set_result(self, *args):
        pass


def run(split, profiles, output):
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", ANONYMIZED_TELEMETRY="False")
    import chromadb

    from app.agents.router_agent import classify
    from app.config.settings import Settings
    from app.repositories.chroma_repository import ChromaRepository
    from app.services.document_service import DocumentService
    from app.services.embedding_service import embed_single, initialise_embedding_model
    from app.services.orchestration import Orchestrator
    from app.services.retrieval import retrieve

    data = build(split)
    if digest(data) != HASHES[split]:
        raise ValueError("Unfrozen data")
    cfg = Settings(
        _env_file=None,
        ORCHESTRATION=True,
        CLOUD_ENABLED=False,
        TENANT_INFERENCE={},
        EMBEDDING_MODEL_NAME="all-MiniLM-L6-v2",
        ANSWER_MODE="extract",
        RETRIEVAL_TOP_K=5,
        RETRIEVAL_CONFIDENCE_THRESHOLD=0.25,
    )
    stats, inputs, pages = extraction(data["documents"], cfg)
    initialise_embedding_model(cfg.EMBEDDING_MODEL_NAME)
    from chromadb.config import Settings as VectorSettings

    client = chromadb.EphemeralClient(settings=VectorSettings(anonymized_telemetry=False))
    print("extraction", dict(stats), flush=True)
    records = {"hash": digest(data), "extraction": stats, "runs": {}}
    for profile in profiles:
        chunk, search = PROFILES[profile]
        path = (
            Path.home()
            / ".cache/huggingface/hub/models--cross-encoder--ms-marco-MiniLM-L6-v2/snapshots/233902d25c440f23af6f7d6e94d2946bac0bee0a"
        )
        s = cfg.model_copy(
            update=dict(
                CHUNK_STRATEGY=chunk,
                SEARCH_MODE=search,
                LOCAL_RERANKER=str(path) if profile == "rerank" else "",
            )
        )
        col = client.create_collection("field" + uuid4().hex, metadata={"hnsw:space": "cosine"})
        repo = ChromaRepository(col, model=s.EMBEDDING_MODEL_NAME)
        ingest = DocumentService(repo, s)
        ids = {}
        for src, (b, typ, parsed) in inputs.items():
            # Reuse the real parsed pages, never the reference text.
            with patch("app.services.document_service.parse_pdf", return_value=parsed):
                ids[ingest.ingest("bench", b, src + "." + typ, typ).doc_id] = src
        service = Orchestrator(s, repo, Cold(), None)
        total = Counter()
        ranks = Counter()
        logs = []
        times = []
        for case in data["cases"]:
            q, kind, labels, _ = case
            t = perf_counter()
            vec = embed_single(q)
            u = perf_counter()
            diag = {}
            rows = retrieve(repo, "bench", q, vec, s, 5, diag)
            if profile == "rerank" and "best" not in diag:
                raise RuntimeError("Missing reranker")
            if search == "legacy":
                rows = [r for r in rows if r.score >= s.RETRIEVAL_CONFIDENCE_THRESHOLD]
            v = perf_counter()
            result = service.query("bench", q, mode="document", local_only=True)
            times.append([(u - t) * 1000, (v - u) * 1000, (perf_counter() - v) * 1000])
            hits = [ids[r.doc_id] for r in rows]
            metrics = score(case, result, ids, pages)
            total.update(metrics)
            ranking = rank({label[0] for label in labels}, hits)
            ranks.update(ranking)
            logs.append(
                dict(
                    q=q,
                    kind=kind,
                    answer=result.answer,
                    quotes=[[ids[c.doc_id], c.page_number, c.quote] for c in result.citations],
                    hits=hits,
                    metrics=metrics,
                    rank=ranking,
                )
            )
        total["general"] = sum(classify(q, "general") == "general" for q, _ in data["general"])
        ms = [
            [round(sorted(a)[math.ceil(len(a) * p) - 1], 2) for p in (0.5, 0.95)]
            for a in zip(*times, strict=True)
        ]
        print(profile, col.count(), dict(total), dict(ranks), ms, flush=True)
        records["runs"][profile] = dict(
            chunks=col.count(), totals=total, ranks=ranks, ms=ms, logs=logs
        )
        output.write_text(json.dumps(records, indent=2), encoding="utf8")


if __name__ == "__main__":
    logging.disable(logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("split", choices=HASHES)
    parser.add_argument("output", type=Path)
    parser.add_argument("profiles", nargs="+", choices=PROFILES)
    args = parser.parse_args()
    run(args.split, args.profiles, args.output)
