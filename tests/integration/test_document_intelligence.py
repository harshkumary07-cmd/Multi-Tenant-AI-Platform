"""Synthetic document acceptance with optional real local English OCR."""

import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest
from PIL import Image

from app.config.settings import Settings
from app.models.exceptions import (
    CorruptFileError,
    EmptyDocumentError,
    FileTooLargeError,
    InvalidFileTypeError,
    VectorStoreError,
)
from app.rag.parsers import ocr
from app.rag.parsers.csv_parser import parse_csv
from app.rag.parsers.pdf_parser import extract, parse_pdf
from app.repositories.chroma_repository import ChromaRepository
from app.services.document_service import DocumentService, validate_upload
from scripts.evaluate_extraction import distance, fixtures, image, measure, pdf

real_ocr = pytest.mark.skipif(
    not (shutil.which("tesseract") or Path(ocr.executable()).is_file()),
    reason="requires installed Tesseract with eng",
)
pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def docs():
    return {n: (d, p, r) for n, d, p, r in fixtures("dev")}


def settings(**kw):
    return Settings(_env_file=None, **kw)


@pytest.mark.parametrize(
    "name", ["native", "columns", "technical", "numbers", "bordered", "borderless"]
)
def test_layout(docs, name, monkeypatch):
    monkeypatch.setattr(
        "app.rag.parsers.pdf_parser.recognize", lambda *_: pytest.fail("unneeded OCR")
    )
    data, pages, rows = docs[name]
    result = extract(data, "pdf", settings())
    assert result.status == "complete"
    for n, expected in enumerate(pages, 1):
        page = result.pages[n - 1]
        assert page.number == n and page.method == "native"
        assert all(e.box for e in page.elements)
        if rows:
            assert page.elements[0].rows == rows
        else:
            assert [e.text for e in page.elements] == expected


def test_page_evidence_and_partial():
    body = [(30, 780, "HEADER"), (30, 600, "Series 009"), (30, 15, "2")]
    doc = extract(pdf([body, [], body]), "pdf", settings())
    assert doc.status == "partial" and doc.warnings == ["page 2: empty"]
    assert doc.text.count("HEADER") == 2
    assert [e.kind for e in doc.pages[2].elements] == ["header", "paragraph", "page_number"]


@real_ocr
@pytest.mark.parametrize("name", ["scan", "mixed", "image"])
def test_real_ocr(docs, name):
    doc = extract(docs[name][0], "png" if name == "image" else "pdf", settings())
    page = doc.pages[-1]
    assert page.method == "ocr" and page.confidence is not None
    assert 0 <= page.confidence <= 100 and "731" in doc.text
    if name == "mixed":
        assert doc.pages[0].method == "native" and "240 V" in doc.text


@real_ocr
def test_jpeg_worker():
    doc = parse_pdf(
        image([(50, 700, "Safety channel 731 for all radios")], "JPEG"),
        "doc.jpg",
        settings(),
        "jpeg",
    )
    assert not isinstance(doc, str) and "731" in doc.text


def test_worker_and_failures(docs):
    with pytest.raises(CorruptFileError):
        parse_pdf(docs["corrupt"][0], "bad.pdf")
    with pytest.raises(EmptyDocumentError):
        parse_pdf(docs["blank"][0], "empty.pdf")
    with pytest.raises(CorruptFileError):
        extract(b"\x89PNG\r\n\x1a\nbad", "png", settings())


def test_encrypted():
    from io import BytesIO

    from reportlab.pdfgen.canvas import Canvas

    out = BytesIO()
    c = Canvas(out, encrypt="synthetic-only")
    c.drawString(20, 300, "Protected content")
    c.save()
    with pytest.raises(CorruptFileError):
        extract(out.getvalue(), "pdf", settings())


@pytest.mark.parametrize(
    ("name", "limit"),
    [
        ("technical", {"MAX_DOCUMENT_PAGES": 1}),
        ("image", {"MAX_IMAGE_PIXELS": 10000}),
        ("native", {"MAX_EXTRACTED_CHARS": 20}),
        ("bordered", {"MAX_TABLE_CELLS": 5}),
        ("borderless", {"MAX_TABLE_CELLS": 5}),
    ],
)
def test_limits(name, limit, docs):
    with pytest.raises(FileTooLargeError):
        extract(docs[name][0], "png" if name == "image" else "pdf", settings(**limit))


@pytest.mark.parametrize("name", ["../secret.pdf", "C:\\bad.pdf", "wrong.jpg", "a/b.pdf", ".."])
def test_path(name):
    with pytest.raises(InvalidFileTypeError):
        validate_upload(b"%PDF-1.4", name, "pdf", 50)


def test_signature_and_csv():
    for data, kind in [
        (b"%PDF-1.4", "csv"),
        (b"GIF89a", "png"),
        (b"data", "jpeg"),
        (b"data", "txt"),
    ]:
        with pytest.raises(InvalidFileTypeError):
            validate_upload(data, "x." + kind, kind, 50)
    assert "001" in parse_csv(b"id,cost\n001,10.00\n", "a.csv")
    assert "10.00" in parse_csv(b"id,cost\n001,10.00\n", "a.csv")


@pytest.mark.parametrize(
    "exc,kind",
    [
        (subprocess.TimeoutExpired("ocr", 1), FileTooLargeError),
        (FileNotFoundError(), CorruptFileError),
    ],
)
def test_ocr_errors(monkeypatch, exc, kind):
    monkeypatch.setattr(ocr.subprocess, "run", Mock(side_effect=exc))
    with pytest.raises(kind):
        ocr.recognize(Image.new("RGB", (200, 200)), settings())


def test_metrics():
    assert distance("kitten", "sitting") == 3
    m = measure([["001", "12.50"]], {1: "001 12.51"}, [["001", "12.50"]], [["001", "12.51"]])
    assert m["numbers"] == m["cells"] == "1/2" and m["cer"] == "1/9" and m["wer"] == "1/2"


@pytest.mark.isolation
def test_concurrent_exact_upload_retry_and_provenance(chroma_collection, monkeypatch, docs):
    repo = ChromaRepository(chroma_collection)

    def embed(chunks, batch_size):
        for c in chunks:
            c.embedding = [1.0] + [0.0] * 383

    counted = Mock(side_effect=embed)
    monkeypatch.setattr("app.services.document_service.embed_chunks", counted)
    cache = Mock()
    service = DocumentService(repo, settings(), cache)

    def upload(name, owner="a"):
        return service.ingest(owner, docs["technical"][0], name, "pdf")

    with ThreadPoolExecutor(4) as pool:
        records = list(pool.map(upload, ["a.pdf", "a.pdf", "b.pdf", "c.pdf"]))
    assert len({r.doc_id for r in records}) == 1
    assert sum(r.duplicate for r in records) == 3
    assert all(r.filename == records[0].filename for r in records)
    assert counted.call_count == cache.invalidate_user_cache.call_count == 1
    other = upload("other.pdf", "b")
    assert not other.duplicate and other.doc_id != records[0].doc_id
    raw = chroma_collection.get(where={"user_id": "a"})
    assert {m["page_number"] for m in raw["metadatas"]} == {1, 2}
    for text, meta in zip(raw["documents"], raw["metadatas"], strict=True):
        assert text in docs["technical"][1][meta["page_number"] - 1]
    assert repo.search_chunks("a", [1.0] + [0.0] * 383, 1)[0].page_number in (1, 2)
    with monkeypatch.context() as fail:
        fail.setattr(repo, "add_chunks", Mock(side_effect=VectorStoreError("failed")))
        with pytest.raises(VectorStoreError):
            upload("retry.pdf", "retry")
    assert not upload("retry.pdf", "retry").duplicate
    assert upload("retry.pdf", "retry").duplicate


def test_csv_expansion_and_ragged_rows():
    with pytest.raises(FileTooLargeError):
        parse_csv(b"LongColumnName\na\nb\nc\n", "x.csv", 30)
    repo = Mock()
    repo.find_duplicate.return_value = None
    with pytest.raises(FileTooLargeError):
        DocumentService(repo, settings(MAX_TABLE_CELLS=5)).ingest(
            "a", b"a,b,c\nx\n", "x.csv", "csv"
        )
    repo.add_chunks.assert_not_called()


def test_multipage_tables():
    def grid(identifier):
        return [
            (50 + j * 160, 700 - i * 40, value)
            for i, row in enumerate(
                [["ID", "V", "kg"], [identifier, "240", "1.20"], ["010", "120", "2.00"]]
            )
            for j, value in enumerate(row)
        ]

    result = extract(pdf([grid("001"), grid("002")]), "pdf", settings())
    assert [(p.number, p.elements[0].rows[1]) for p in result.pages] == [
        (1, ["001", "240", "1.20"]),
        (2, ["002", "240", "1.20"]),
    ]


@real_ocr
def test_simultaneous_scans(docs):
    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(lambda name: parse_pdf(docs[name][0], name + ".pdf"), ["scan", "mixed"])
        )
    assert all(isinstance(v, str) and "731" in v for v in results)
