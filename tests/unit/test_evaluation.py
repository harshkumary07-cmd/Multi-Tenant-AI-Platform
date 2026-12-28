from math import log2
from types import SimpleNamespace

import pytest

from app.config.settings import Settings, validate_startup_config
from app.models.exceptions import ConfigurationError, EmptyDocumentError
from app.services.chunking_service import chunk_text
from scripts.evaluate import metrics, score, summarize
from scripts.evaluation_data import FACTS, cases, documents, owner


def test_hand_rankings():
    ranked = ["x", "a", "a", "b"]
    relevant = {"a", "b"}
    assert metrics(ranked, relevant, 3) == pytest.approx(
        dict(recall=0.5, precision=1 / 3, rr=0.5, hit=1, ndcg=(1 / log2(3)) / (1 + 1 / log2(3)))
    )
    assert metrics(ranked, relevant, 4)["ndcg"] == pytest.approx(
        (1 / log2(3) + 1 / log2(5)) / (1 + 1 / log2(3))
    )
    assert metrics(["a"], relevant, 5)["precision"] == 0.2
    assert not any(metrics(ranked, relevant, 1).values())
    with pytest.raises(ValueError):
        metrics(ranked, relevant, 0)


def test_evidence_and_negative_denominators():
    trials = cases("dev")
    case = next(c for c in trials if c.category == "sections")
    key = case.evidence[0]
    hit = SimpleNamespace(doc_id=key.split(".")[0], text=FACTS[key])
    negative = next(c for c in trials if not c.answerable)
    row = summarize([score(case, [hit], 1), score(negative, [hit], 1), score(negative, [], 1)])
    assert row["recall"] == 1 and row["complete"] == 0
    assert row["negative_accept"] == 0.5


def test_split_and_labels():
    dev, held = cases("dev"), cases("held")
    all_cases = dev + held
    assert len({c.id for c in all_cases}) == len(all_cases) == 48
    assert not {c.question for c in dev}.intersection(c.question for c in held)
    for case in all_cases:
        assert bool(case.answer) == case.answerable
        for key in case.evidence:
            doc = key.split(".")[0]
            assert owner(doc) == case.tenant and FACTS[key] in documents()[doc]


def test_long_unbroken_input_and_overlap():
    chunks = chunk_text("a" * 100000 + "final", "manual", "ridge", "file", 512, 50)
    assert len(chunks) > 190 and chunks[-1].text.endswith("final")
    assert all(
        20 <= len(c.text) <= 512 and c.source == "file" and c.user_id == "ridge" for c in chunks
    )
    assert len({c.chunk_id for c in chunks}) == len(chunks)
    assert len({c.text for c in chunks}) < len(chunks)
    text = "".join(str(i % 10) for i in range(800))
    assert chunk_text(text, "m", "ridge", "file", 512, 50)[1].text == text[462:]
    with pytest.raises(EmptyDocumentError):
        chunk_text("   ", "doc", "ridge", "file", 512, 50)


def test_negative_overlap():
    with pytest.raises(ConfigurationError, match="CHUNK_OVERLAP"):
        validate_startup_config(Settings(CHUNK_OVERLAP_TOKENS=-1))
