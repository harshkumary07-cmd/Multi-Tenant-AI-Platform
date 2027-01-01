"""Strict public synthetic benchmark summaries, never tenant samples."""

import hashlib
import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

Hex = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Numeric = Annotated[float, Field(ge=0, le=1e10, allow_inf_nan=False)]
DEFINITIONS = {
    "recall": "Mean fraction of reference documents found at 5 (positive questions)",
    "precision": "Mean distinct relevant documents / 5 (positive questions)",
    "hit": "Fraction with any reference at 5",
    "rr": "Mean reciprocal rank of first relevant document at 5",
    "ndcg": "Binary discounted document gain / ideal gain at 5",
    "complete": "Fraction retrieving all required documents at 5",
    "negative_accept": "Fraction of absent questions retrieving any passage",
    "positive_n": "Questions with reference values including conflicts",
    "negative_n": "Absent questions excluding ambiguous prompts",
    "required": "Reference values including units",
    "recovered": "Reference values present with exact numeric boundaries",
    "exact": "Positive questions with exactly the reference numerical values",
    "false_answers": "Absent questions with an answer or invalid model JSON (failed abstention)",
    "abstained": "Absent questions without an answer",
    "rejected": "Positive questions with no answer",
    "multi_n": "Multi-attribute questions",
    "multi_exact": "Multi-attribute questions with exact value sets",
    "conflicts": "Conflict questions classified conflicting",
    "conflict_n": "Conflict questions",
    "ambiguous": "Ambiguities classified ambiguous",
    "partial": "Partial decision count",
    "citations": "Cited atomic claims",
    "supported": "Citations from a labelled document with quote present and expected value in claim and quote",
    "unsupported": "Citations failing that support check",
    "structured": "Valid JSON with a string array named values and no additional keys",
    "route_correct": "Correct explicit general vs document branch",
    "p50_ms": "Median elapsed milliseconds",
    "p95_ms": "Nearest rank p95 elapsed milliseconds",
    "chunks": "Indexed passages",
    "index_ms": "Indexing elapsed milliseconds",
    "exact_pages": "Whitespace-normalized exact page transcriptions",
    "cer": "Character edit distance / reference characters",
    "ocr_pages": "Pages processed using OCR",
    "tokens": "Sum of reported local prompt and completion tokens",
    "usage_n": "Calls reporting both token counts",
    "memory_mib": "Ollama resident model MiB sampled after generation",
}


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


class Run(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, protected_namespaces=())
    version: Literal[1] = 1
    run: str = Field(pattern="^[a-f0-9]{32}$")
    timestamp: int = Field(gt=0, lt=4102444800)
    revision: str = Field(pattern=r"^[0-9a-f]{40}(-dirty)?$")
    implementation: Hex
    dataset: Literal["atlas-synthetic-v1"]
    fingerprint: Hex
    split: Literal["dev", "final"]
    environment: str = Field(pattern=r"^(Windows|Linux|Darwin) python [0-9.]{3,12}$")
    task: Literal["retrieval", "answer", "extraction", "model", "routing"]
    n: int = Field(ge=1, le=1000)
    profile: Literal[
        "legacy",
        "hybrid",
        "reranked",
        "structure",
        "adaptive",
        "explicit",
        "tinyllama:latest",
        "mistral:latest",
        "llama3:latest",
    ]
    configuration: Hex
    components: Literal[
        "MiniLM + ephemeral Chroma",
        "PDFium + Tesseract",
        "Ollama supplied evidence",
        "explicit classifier",
    ]
    metrics: dict[str, Numeric]
    model_digest: Hex | None = None

    @model_validator(mode="after")
    def validate_summary(self) -> "Run":
        if (
            not self.metrics
            or self.metrics.keys() - DEFINITIONS.keys()
            or self.configuration != digest(self.config())
        ):
            raise ValueError("Unknown evaluation summary")
        return self

    def config(self) -> dict[str, object]:
        search = self.task in {"retrieval", "answer"}
        return dict(
            profile=self.profile,
            task=self.task,
            components=self.components,
            embedding="all-MiniLM-L6-v2" if search else None,
            chunking=("structure 128/12" if self.profile == "structure" else "fixed 512/50")
            if search
            else None,
            retrieval=(
                "legacy 0.25"
                if self.profile in {"legacy", "structure"}
                else "hybrid depth 10 RRF 10"
            )
            if search
            else None,
            k=5 if search else None,
            reranker="ms-marco-MiniLM-L6-v2" if self.profile == "reranked" else None,
            verification="extract" if self.task == "answer" else None,
            model_digest=self.model_digest,
            provider="ollama" if self.task == "model" else None,
        )


def read_runs(path: Path) -> list[Run]:
    if not path.exists():
        return []
    if path.is_symlink() or path.stat().st_size > 256000:
        raise ValueError("Invalid archive")
    with path.open("rb") as stream:
        data = stream.read(256001)
    if len(data) > 256000:
        raise ValueError("Oversized archive")
    result: list[Run] = TypeAdapter(Annotated[list[Run], Field(max_length=80)]).validate_json(data)
    return result
