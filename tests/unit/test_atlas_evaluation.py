import json
from collections import Counter
from types import SimpleNamespace

import pytest

from app.evaluation import Run, digest, read_runs
from scripts.evaluate_atlas import dataset, grade, latency, ranking


def test_splits_and_exact_values():
    assert latency(list(range(100, 0, -1))) == {"p50_ms": 50.5, "p95_ms": 95}
    dev, final = dataset("dev"), dataset("final")
    assert digest(dev) != digest(final)
    assert len(final["cases"]) == 15
    assert {row[0] for row in dev["cases"]}.isdisjoint(row[0] for row in final["cases"])
    counts = Counter()
    grade("118 V and 4 kg", ["18 V", "4 kg"], "multi", counts)
    assert counts["exact"] == 0 and counts["recovered"] == 1
    ranks = ranking([0, 2], [SimpleNamespace(doc_id=i) for i in ("0", "0", "2")])
    assert ranks["recall"] == 1 and ranks["precision"] == 0.4 and ranks["ndcg"] < 1


def test_bounded_evaluation_archive(tmp_path):
    assert read_runs(tmp_path / "missing.json") == []
    raw = dict(
        run="b" * 32,
        timestamp=123456,
        revision="a" * 40,
        implementation="d" * 64,
        dataset="atlas-synthetic-v1",
        fingerprint=digest(dataset("final")),
        split="final",
        environment="Windows python 3.11.5",
        task="routing",
        profile="explicit",
        components="explicit classifier",
        n=15,
        metrics={"route_correct": 15},
    )
    raw["configuration"] = digest(Run.model_construct(**raw).config())
    path = tmp_path / "archive.json"
    path.write_text(json.dumps([raw]))
    assert read_runs(path)[0].n == 15
    for change in (
        dict(profile="private"),
        dict(metrics={"secret": 1}),
        dict(configuration="a" * 64),
        dict(n=-1),
        dict(text="private"),
    ):
        path.write_text(json.dumps([{**raw, **change}]))
        with pytest.raises(ValueError):
            read_runs(path)
    path.write_bytes(b" " * 256001)
    with pytest.raises(ValueError):
        read_runs(path)
