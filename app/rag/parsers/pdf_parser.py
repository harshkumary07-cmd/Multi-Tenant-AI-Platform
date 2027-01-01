"""Page-aware extraction. Native words and digital tables precede raster fallback."""

import io
import json
import math
import os
import re
import signal
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from itertools import pairwise
from time import perf_counter
from typing import Any

import pdfplumber
import pypdfium2 as pdfium
from PIL import Image

from app.config.settings import Settings
from app.models.exceptions import CorruptFileError, EmptyDocumentError, FileTooLargeError
from app.rag.parsers.ocr import recognize
from app.runtime import remaining

PDF_MAGIC = b"%PDF-"
MIN_LINE_LENGTH = 10
Box = tuple[float, float, float, float]
Word = dict[str, Any]


@dataclass
class Element:
    kind: str
    text: str
    box: Box | None = None
    rows: list[list[str]] = field(default_factory=list)


@dataclass
class Page:
    number: int
    method: str
    elements: list[Element]
    confidence: float | None = None
    ocr_ms: float | None = None


@dataclass
class Extraction:
    pages: list[Page]
    warnings: list[str]

    @property
    def status(self) -> str:
        return "partial" if self.warnings else "complete"

    @property
    def text(self) -> str:
        return "\n\n".join("\n".join(e.text for e in page.elements) for page in self.pages)


def validate_pdf_bytes(file_bytes: bytes, filename: str) -> None:
    if not file_bytes.startswith(PDF_MAGIC):
        raise CorruptFileError("Invalid PDF signature")


def clean_text(raw_text: str) -> str:
    """Legacy flat-text cleaner. Structured pages retain short evidence."""
    text = re.sub(r"-\n([a-zA-Z])", r"\1", raw_text)
    return " ".join(
        s.strip()
        for s in re.sub(r"[ \t]+", " ", text).splitlines()
        if len(s.strip()) >= MIN_LINE_LENGTH
    )


def _table(rows: list[list[str]], box: Box) -> Element:
    return Element(
        "table", "\n".join(json.dumps(row, ensure_ascii=False) for row in rows), box, rows
    )


def _box(words: list[Word]) -> Box:
    return (
        min(w["x0"] for w in words),
        min(w["top"] for w in words),
        max(w["x1"] for w in words),
        max(w["bottom"] for w in words),
    )


def _aligned(lines: list[list[Word]], limit: int) -> Element | None:
    """Conservative borderless case: repeated left anchors, numeric data and wide gutters."""
    if len(lines) < 3 or len(lines[0]) < 3:
        return None
    anchors = [w["x0"] for w in lines[0]]
    if not any(re.search(r"\d", w["text"]) for line in lines[1:] for w in line):
        return None
    rows: list[list[str]] = []
    for line in lines:
        if any(b["x0"] - a["x1"] < 15 for a, b in pairwise(line)):
            return None
        if len(line) < 2:
            return None
        row = [""] * len(anchors)
        for w in line:
            matches = [i for i, x in enumerate(anchors) if abs(x - w["x0"]) <= 3]
            if len(matches) != 1 or row[matches[0]]:
                return None
            row[matches[0]] = w["text"]
        if (len(rows) + 1) * len(anchors) > limit:
            raise FileTooLargeError("Table cell budget exceeded")
        rows.append(row)
    return _table(rows, _box([w for line in lines for w in line]))


def _native(page: Any, settings: Settings, warnings: list[str], n: int) -> list[Element]:
    if len(page.chars) > settings.MAX_EXTRACTED_CHARS or len(page.edges) > 2000:
        raise FileTooLargeError("PDF layout budget exceeded")
    words = page.extract_words()
    elements = []
    if len(page.horizontal_edges) * len(page.vertical_edges) > max(
        20000, settings.MAX_TABLE_CELLS * 4
    ):
        raise FileTooLargeError("Grid complexity exceeded")
    if len(page.edges) >= 4:
        for table in page.find_tables():
            if len(table.cells) > settings.MAX_TABLE_CELLS:
                raise FileTooLargeError("Table cell budget exceeded")
            matrix = table.extract()
            if not matrix or len(matrix) < 2 or any(c is None for r in matrix for c in r):
                warnings.append(f"page {n}: ambiguous table, text only")
                continue
            rows = [[v.strip() for v in row] for row in matrix]
            if not any(any(r) for r in rows):
                continue
            left, top, right, bottom = table.bbox
            elements.append(_table(rows, table.bbox))
            words = [
                w
                for w in words
                if not (
                    left <= (w["x0"] + w["x1"]) / 2 < right
                    and top <= (w["top"] + w["bottom"]) / 2 < bottom
                )
            ]
    lines: list[list[Word]] = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if not lines or abs(lines[-1][0]["top"] - w["top"]) > 3:
            lines.append([])
        lines[-1].append(w)
    for line in lines:
        line.sort(key=lambda w: w["x0"])
    aligned = _aligned(lines, settings.MAX_TABLE_CELLS)
    if aligned:
        elements.append(aligned)
        lines = []
    # Split side-by-side columns only with a repeated, consistent middle gutter.
    mid = page.width / 2
    pairs = [
        (a["x1"], b["x0"])
        for line in lines
        for a, b in pairwise(line)
        if b["x0"] - a["x1"] >= 20 and abs(b["x0"] - mid) < page.width * 0.14
    ]
    if len(pairs) >= 2 and max(a for a, b in pairs) < min(b for a, b in pairs):
        cut = (max(a for a, b in pairs) + min(b for a, b in pairs)) / 2
        if not any(w["x0"] < cut < w["x1"] for w in words):
            lines = [
                [w for w in line if (w["x0"] < cut) == left]
                for left in (True, False)
                for line in lines
            ]
    for line in lines:
        if not line:
            continue
        box = _box(line)
        text = " ".join(w["text"] for w in line).strip()
        if not text:
            continue
        kind = "paragraph"
        if box[1] < 40 or box[3] > page.height - 40:
            kind = "header" if box[1] < 40 else "footer"
            if re.fullmatch(r"(?:page\s*)?\d+(?:\s*(?:of|/)\s*\d+)?", text, re.I):
                kind = "page_number"
        elif re.match(r"(?:[-*\u2022]|\d+[.)])\s", text):
            kind = "list"
        elif text.isupper() or box[3] - box[1] >= 17:
            kind = "heading"
        if kind == "paragraph" and elements and elements[-1].kind == kind:
            prev = elements[-1]
            if prev.box and 0 <= box[1] - prev.box[3] < 7 and abs(box[0] - prev.box[0]) < 10:
                prev.text += " " + text
                prev.box = (prev.box[0], prev.box[1], max(prev.box[2], box[2]), box[3])
                continue
        elements.append(Element(kind, text, box))
    if any(e.kind == "table" for e in elements):
        elements.sort(key=lambda e: e.box[1] if e.box else 0)
    return elements


def _ocr(image: Image.Image, n: int, s: Settings, warnings: list[str]) -> Page:
    start = perf_counter()
    text, score = recognize(image, s)
    elapsed = (perf_counter() - start) * 1000
    if not text.strip():
        warnings.append(f"page {n}: unreadable")
        return Page(n, "ocr", [], score, elapsed)
    if score is None or score < 70:
        warnings.append(f"page {n}: uncertain OCR")
    if sum(bool(re.search(r"\d", line)) for line in text.splitlines()) >= 2:
        warnings.append(f"page {n}: possible scanned table, text only")
    return Page(n, "ocr", [Element("paragraph", text)], score, elapsed)


def extract(data: bytes, kind: str, s: Settings) -> Extraction:
    warnings: list[str] = []
    pages: list[Page] = []
    total = 0
    try:
        if kind in ("png", "jpeg"):
            with Image.open(io.BytesIO(data), formats=[kind.upper()]) as image:
                if getattr(image, "n_frames", 1) != 1:
                    raise CorruptFileError("Multi-frame images unsupported")
                pages.append(_ocr(image, 1, s, warnings))
        else:
            validate_pdf_bytes(data, "")
            with pdfium.PdfDocument(data) as renderer:
                if len(renderer) > s.MAX_DOCUMENT_PAGES:
                    raise FileTooLargeError("PDF page budget exceeded")
                with pdfplumber.open(io.BytesIO(data)) as pdf:
                    if pdf.doc.encryption or len(pdf.pages) != len(renderer):
                        raise CorruptFileError("Protected or inconsistent PDF")
                    for n, page in enumerate(pdf.pages, 1):
                        elements = _native(page, s, warnings, n)
                        text = " ".join(e.text for e in elements)
                        density = len(text.strip()) / max(1, page.width * page.height)
                        raster = any(
                            im["width"] * im["height"] > page.width * page.height * 0.2
                            for im in page.images
                        )
                        body = any(
                            e.kind not in {"header", "footer", "page_number"} for e in elements
                        )
                        if page.images and (not body or (raster and density < 0.00004)):
                            p = renderer[n - 1]
                            width, height = p.get_size()
                            scale = min(
                                s.OCR_DPI / 72, math.sqrt(s.MAX_IMAGE_PIXELS / (width * height))
                            )
                            if (
                                math.ceil(width * scale) * math.ceil(height * scale)
                                > s.MAX_IMAGE_PIXELS
                            ):
                                scale *= 0.99
                            if (
                                math.ceil(width * scale) * math.ceil(height * scale)
                                > s.MAX_IMAGE_PIXELS
                            ):
                                raise FileTooLargeError("Render budget exceeded")
                            bitmap = p.render(scale=scale)
                            try:
                                result = _ocr(bitmap.to_pil(), n, s, warnings)
                            finally:
                                bitmap.close()
                                p.close()
                            if elements:
                                native = " ".join(text.split()).casefold()
                                result.elements = [
                                    e
                                    for e in result.elements
                                    if " ".join(e.text.split()).casefold() != native
                                ]
                                for e in result.elements:
                                    e.text = "\n".join(
                                        line
                                        for line in e.text.splitlines()
                                        if " ".join(line.split()).casefold() not in native
                                    )
                                result.elements = elements + [e for e in result.elements if e.text]
                                result.method = "native+ocr"
                                warnings.append(f"page {n}: mixed layout, verify order")
                        else:
                            if not elements:
                                warnings.append(f"page {n}: empty")
                            if raster:
                                warnings.append(f"page {n}: image region not transcribed")
                            result = Page(n, "native", elements)
                        if "(cid:" in text or "\ufffd" in text:
                            warnings.append(f"page {n}: suspicious glyphs")
                        total += sum(len(e.text) for e in result.elements)
                        if total > s.MAX_EXTRACTED_CHARS:
                            raise FileTooLargeError("Text budget exceeded")
                        pages.append(result)
                        page.close()
    except (FileTooLargeError, CorruptFileError, MemoryError):
        raise
    except Image.DecompressionBombError:
        raise FileTooLargeError("Image pixel budget exceeded") from None
    except Exception:
        raise CorruptFileError("Invalid or protected document") from None
    doc = Extraction(pages, warnings)
    if not doc.text.strip():
        raise EmptyDocumentError("No readable content")
    if len(doc.text) > s.MAX_EXTRACTED_CHARS:
        raise FileTooLargeError("Text budget exceeded")
    return doc


def render(
    command: list[str], payload: bytes, timeout: float
) -> subprocess.CompletedProcess[bytes]:
    posix = os.name == "posix"
    with subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=posix,
    ) as child:
        try:
            output, _ = child.communicate(payload, timeout=timeout)
            return subprocess.CompletedProcess(command, child.returncode, output)
        except BaseException:
            if sys.platform != "win32":
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                child.kill()
            child.wait()
            raise


def parse_pdf(
    file_bytes: bytes, filename: str, settings: Settings | None = None, kind: str = "pdf"
) -> Extraction | str:
    """Keep the existing two-argument plain text API. Isolate untrusted rendering."""
    config = settings or Settings()
    limits = {
        key: getattr(config, key)
        for key in (
            "MAX_DOCUMENT_PAGES",
            "MAX_IMAGE_PIXELS",
            "MAX_EXTRACTED_CHARS",
            "MAX_TABLE_CELLS",
            "OCR_DPI",
            "OCR_LANGUAGE",
            "OCR_TIMEOUT_SECONDS",
        )
    }
    try:
        proc = render(
            [sys.executable, "-m", "app.rag.parsers.pdf_parser", kind, json.dumps(limits)],
            file_bytes,
            remaining(config.UPLOAD_TIMEOUT_SECONDS),
        )
        if proc.returncode == 2:
            raise FileTooLargeError("Extraction budget exceeded")
        if proc.returncode == 3:
            raise EmptyDocumentError("No readable content")
        if proc.returncode:
            raise CorruptFileError("Unable to extract document")
        raw = json.loads(proc.stdout)
        pages = []
        for p in raw["pages"]:
            p["elements"] = [Element(**e) for e in p["elements"]]
            pages.append(Page(**p))
        doc = Extraction(pages, raw["warnings"])
        return doc if settings else doc.text
    except subprocess.TimeoutExpired:
        raise FileTooLargeError("Extraction deadline exceeded") from None


if __name__ == "__main__":
    if sys.platform.startswith("linux"):
        import resource

        cap = 1024**3
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    try:
        output = extract(sys.stdin.buffer.read(), sys.argv[1], Settings(**json.loads(sys.argv[2])))
        sys.stdout.write(json.dumps(asdict(output)))
    except (FileTooLargeError, MemoryError):
        sys.exit(2)
    except EmptyDocumentError:
        sys.exit(3)
