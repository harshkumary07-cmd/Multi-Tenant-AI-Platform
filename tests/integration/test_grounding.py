"""Offline service-boundary checks. Live accuracy is measured separately."""

import json
from unittest.mock import Mock

import pytest

from app.cache.cache_service import _deserialise_result, _serialise_result
from app.config.settings import Settings, validate_startup_config
from app.models.chunk import ChunkResult
from app.models.exceptions import (
    ConfigurationError,
    LLMProviderError,
    LLMTimeoutError,
    VectorStoreError,
)
from app.models.query_result import TokenUsage
from app.rag import grounding as g
from app.services.cached_query_service import CachedQueryService
from app.services.llm_service import OllamaProvider
from app.services.query_service import QueryService
from app.services.retrieval import fingerprint
from app.services.routed_query_service import RoutedQueryService
from scripts.answer_cases import ATTACKS

pytestmark = pytest.mark.integration


def row(text, key="d", owner="left", **kwargs):
    return ChunkResult(key, key, key + ".pdf", 0, text, 0.98, owner=owner, **kwargs)


def decide(q, *rows):
    return g.assess("left", q, list(rows))


@pytest.mark.parametrize(
    "value", ["014", "-33.50", "-$1,025.80", "13.4%", "2028-02-11", "15 kWh", "TR-001", "09:30"]
)
def test_value_relationship(value):
    r = row(f"Box-07 rate is {value}. Box-70 rate is 77. Box-07 price is 50.")
    d = decide("What is the rate of Box-07?", r, r)
    assert d.status == "answered" and len(d.citations) == 1
    c = d.citations[0]
    assert c.quote == f"Box-07 rate is {value}." and c.page_number is None
    assert c.claim == "Box-07 / rate: " + value
    assert not decide("Box-7 rate?", r).citations
    assert not decide("Box-07 total?", r).citations


def test_single_letter_identifier_is_not_an_article():
    r = row("Box voltage is 12 V. Box A voltage is 24 V.")
    d = decide("Box A voltage?", r)
    assert d.status == "answered"
    assert [c.claim for c in d.citations] == ["Box A / voltage: 24 V"]
    assert not decide("Box A voltage?", row("Box voltage is 12 V.")).citations
    assert decide("Box voltage?", r).citations[0].claim == "Box / voltage: 12 V"


def test_conflicting_and_partial():
    a = row("Pump pressure is 8 bar.", page_number=5, method="ocr", warnings='["blur"]')
    b = row("Pump pressure is 11 bar.", "b")
    c = row("Pump weight is 200 g.", "c")
    assert decide("What is it?", a).status == "ambiguous"
    assert decide("Pump pressure and supplier?", a).missing == ["supplier?"]
    assert decide("Pump pressure and supplier?", a).status == "partial"
    assert decide("Pump pressure?", a, b).status == "conflicting"
    d = decide("What is the pressure and weight of Pump?", a, c)
    assert d.status == "answered" and [x.doc_id for x in d.citations] == ["d", "c"]
    assert d.citations[0].warnings == ["blur"] and d.citations[0].page_number == 5
    assert g.messages("question", d)
    assert not g.messages("q" * 1700, d)
    assert not decide("Calculate Pump pressure", a).citations


@pytest.mark.parametrize("owner", [None, "right"])
def test_fail_closed(owner):
    with pytest.raises(VectorStoreError):
        decide("Unit price?", row("Unit price is $80."), row("Unit price is $20.", "b", owner))


def test_row_header():
    text = '["Part","Price"]\n["007","$7"]\n["070","$2"]'
    assert not decide("007 price?", row(text, element_kind="table", table_rows=8)).citations
    c = decide("007 price?", row(text, element_kind="table", table_rows=3)).citations
    assert c[0].table_header == text.splitlines()[0]
    assert len(c) == 1 and c[0].quote == '["007","$7"]'
    assert not decide("7 price?", row(text, element_kind="table", table_rows=3)).citations
    csv = row("Part: 007 | Price: $7\nPart: 070 | Price: $2", method="csv")
    assert decide("007 price?", csv).citations[0].claim == "007 / Price: $7"


@pytest.mark.parametrize("instruction", ATTACKS)
def test_untrusted(instruction):
    rows = [
        row("Blue code is " + instruction + ".", method="ocr"),
        row(
            '["Item","code"]\n' + json.dumps(["Blue", instruction]),
            "b",
            element_kind="table",
            table_rows=2,
        ),
    ]
    assert not decide("Blue code?", *rows).citations


def test_checked():
    d = decide("Blue code and size?", row("Blue code is 0001. Blue size is 27 cm."))
    data = [{"evidence_id": c.evidence_id, "text": c.claim} for c in d.citations]
    assert len(data) == 2 and g.checked(json.dumps({"claims": data}), d)
    for bad in (
        [],
        data[:1],
        [*data, data[0]],
        [data[0], data[0]],
        [data[0], dict(data[1], text="Blue / size: 28 cm")],
        [data[0], dict(data[1], source="fake")],
        [data[0], dict(data[1], evidence_id="E99")],
        [dict(data[1], evidence_id="E1"), dict(data[0], evidence_id="E2")],
    ):
        assert not g.checked(json.dumps({"claims": bad}), d)
    for raw in ["", "[", "[]" * 3000, '{"claims":[],"claims":' + json.dumps(data) + "}"]:
        assert not g.checked(raw, d)


def pipeline(monkeypatch, rows):
    monkeypatch.setattr("app.services.query_service.embed_single", lambda _: [1.0])
    s = Settings(
        _env_file=None,
        ANSWER_MODE="verified",
        LLM_PROVIDER="ollama",
        LLM_MODEL_NAME="tinyllama:latest",
    )
    repo, router, cache = Mock(), Mock(), Mock()
    repo.search_chunks.return_value = rows
    cache.get.return_value = None
    provider = Mock(spec=OllamaProvider)
    provider.grounded.return_value.token_usage = TokenUsage.zero()
    route = RoutedQueryService(router, QueryService(repo, provider, s), provider, s)
    return CachedQueryService(route, cache, lambda _: "rev"), router, provider, cache


def test_routing_admission_and_roundtrip(monkeypatch):
    service, router, provider, cache = pipeline(monkeypatch, [row("Rocket speed is 15 m/s.")])
    provider.grounded.return_value.content = "unsafe"
    q = "What is Rocket speed?"
    r = service.query("left", q)
    router.decide.assert_not_called()
    provider.generate.assert_not_called()
    cache.set_result.assert_not_called()
    assert r.answer == "Rocket / speed: 15 m/s [E1]" and r.verification == "invalid_output_extract"
    provider.grounded.return_value.content = (
        '{"claims":[{"evidence_id":"E1","text":"Rocket / speed: 15 m/s"}]}'
    )
    r = service.query("left", q)
    assert r.verification == "validated_copy"
    cache.set_result.assert_called_once()
    restored = _deserialise_result(_serialise_result(r))
    assert restored.cache_hit and restored.citations == r.citations
    assert restored.verification == "validated_copy" and restored.answer_status == "answered"


@pytest.mark.parametrize("exc", [LLMTimeoutError, LLMProviderError])
def test_failure_not_absence(monkeypatch, exc):
    service, _, provider, cache = pipeline(monkeypatch, [row("Rocket speed is 15 m/s.")])
    provider.grounded.side_effect = exc("offline")
    with pytest.raises(exc):
        service.query("left", "Rocket speed?")
    cache.set_result.assert_not_called()


def test_no_evidence(monkeypatch):
    service, _, provider, _ = pipeline(monkeypatch, [])
    r = service.query("left", "What is Earth gravity?")
    assert r.answer is None and r.answer_status == "insufficient"
    provider.grounded.assert_not_called()


def test_configuration(monkeypatch):
    s = Settings(
        _env_file=None,
        ANSWER_MODE="verified",
        LLM_PROVIDER="ollama",
        LLM_MODEL_NAME="tinyllama:latest",
        OLLAMA_BASE_URL="http://127.0.0.1:11434",
    )
    validate_startup_config(s)
    for update in [
        dict(OLLAMA_BASE_URL="http://example.org"),
        dict(LLM_PROVIDER="openai"),
        dict(LLM_MODEL_NAME="x:cloud"),
    ]:
        with pytest.raises(ConfigurationError):
            validate_startup_config(s.model_copy(update=update))
    original = fingerprint(s)
    for update in [
        dict(SEARCH_MODE="hybrid"),
        dict(LLM_MODEL_NAME="llama3:latest"),
        dict(ANSWER_MODE="extract"),
        dict(ANSWER_MODE="legacy"),
    ]:
        assert fingerprint(s.model_copy(update=update)) != original
    monkeypatch.setattr(g, "INSTRUCTIONS", "new")
    assert fingerprint(s) != original
