# Historical extraction study

The following earlier measurements predate the CPU image and current operating profile. Use the [runbook](operations.md) for current startup and recovery.

## Adaptive ingestion and extraction evidence

The upload route authorizes the tenant before extraction. For PDF, PNG and JPEG a
short-lived Python worker reads bytes through stdin. pdfplumber groups native
words, labels margins without deleting them and tries ruled grids or repeated
wide numeric column anchors. Each table row becomes a JSON array with empty
positions preserved. Ambiguous detected grids retain text with a warning.
Borderless detection targets isolated, aligned, single-token cells. Missed grids,
merged cells, skew, columns and multi-line headers may lose structure or order.

PDFium renders image pages with no body or sparse text over a large raster.
An existing native layer takes priority. Mixed pages suppress matching OCR lines
heuristically and warn about order. Dense pages with large images warn about
untranscribed areas. Small image regions may be missed. Pillow applies EXIF
orientation, grayscale and autocontrast. Local Tesseract uses block segmentation
then sparse mode if no words appear. Only English is enabled. Mean TSV word
confidence below 70 or absent triggers review. This is an uncalibrated heuristic.
Possible scanned tables are text only. No rotation inference for untagged scans.
CSV uses UTF-8 with optional BOM, Windows-1252 then Latin-1. Ambiguous encodings
can still yield incorrect text.

Chunks stay within elements, preserving short evidence. The splitter, MiniLM
384-dimensional vectors and retrieval defaults remain unchanged. Scalar Chroma
metadata includes tenant, source, SHA-256, parser version, page count, 1-based
page, method, zero-based element index, kind and optional confidence and
JSON-encoded native box in PDF points from the top left. Large tables can split
mid-row. Legacy vectors remain searchable without new metadata or backfill.

A 201 response retains storage status complete. Check extraction_status, warnings,
page_count and duplicate. Empty pages beside readable pages produce partial
results. Empty documents, invalid/protected input and unsupported formats fail
before embedding. OCR process failure fails the upload. Limit violations use
the file-size error family. Exact bytes in one tenant return the original ID,
name and timestamp if all indexed chunks exist, without embedding or cache
invalidation. Changed bytes create a new document. Failed writes use best-effort
rollback. Retry incomplete sets. Inspect orphan chunks after crashes. Locks
serialize identical uploads within one process only. Multiple replicas need
coordinated writes before scaling.

Defaults limit uploads to 50 MiB, MAX_DOCUMENT_PAGES to 60, MAX_IMAGE_PIXELS to
8 million, OCR_DPI to 180, MAX_EXTRACTED_CHARS to 500000, MAX_TABLE_CELLS to
5000 per digital table or entire CSV including header. CSV also has a byte
ceiling of four times the character limit. PDF layout checks cap edges and
grid complexity. Ingestion allows 4096 chunks and two active jobs per process.
OCR_TIMEOUT_SECONDS is 15 per attempt with one OpenMP thread. UPLOAD_TIMEOUT_SECONDS
is 120 for the parser subprocess only. Linux applies a 1 GiB virtual address
limit in the worker. Windows lacks that hard limit. Parser allocations may precede
layout checks. Neither multipart spooling, queued bytes, total child memory nor
embedding time has a global budget here. Enforce gateway limits and process
isolation before public use. A worker deadline can leave OCR finishing separately.

Install Python dependencies with `python -m pip install -r requirements-dev.txt`.
ReportLab 4.4.4 generates synthetic data only. Pillow >=12.2.0,<14 and pypdfium2 >=5.9.0,<6 are direct
runtime requirements. CI installs Tesseract and checks English data before
the document suite on pushes and the integration suite on pull requests. Host versions were 12.2.0 and 5.9.0, container versions
13.0.0 and 5.16.1. Install Tesseract 5 with eng on PATH or under Program Files
in Tesseract-OCR. Debian uses `apt-get install tesseract-ocr tesseract-ocr-eng`.
Check `tesseract --list-langs`. OCR_LANGUAGE accepts eng. Local CPU execution
worked on Windows and Linux without extra neural model downloads. PaddleOCR
was not benchmarked. Docker image size increased from 10888885976 to 11017814279
bytes. Final app cgroup peak was 713887744 bytes during the small synthetic run,
excluding external services. Builds use distribution packages and a cached model,
so exact binary versions may drift.

### Reproduce the extraction comparison

From a checkout containing commit 449b7eb, in the activated environment run

```powershell
foreach ($split in 'dev','held') {
    python -m scripts.evaluate_extraction --split $split --baseline
    python -m scripts.evaluate_extraction --split $split
    python -m scripts.evaluate --split $split
}
python -m pytest -p no:cacheprovider --basetemp "$env:TEMP\rag-$([guid]::NewGuid())" -ra --cov=app --cov-report=term
ruff check . --no-cache
mypy app/ --ignore-missing-imports
python -m pip check
```

For Docker use the historical Milestone 03 procedure with a fresh rag03 prefix,
an unused loopback port, cached build via `docker compose build app` and
`python -m scripts.verify_runtime --documents` in place of --compose.
Stop only that project with `docker compose stop -t 45`. The driver provisions
synthetic users and leaves their data in isolated volumes.

Windows Tesseract 5.5.3.20260724. Each split has one generated example per row
plus blank and corrupt PDFs. References are the generator's original strings,
page lists and row matrices. Held-out facts differ but share templates.
Whitespace collapses to single spaces, case and punctuation retained.
Flatten cells in row order for text scoring. Empty output scores as deletions.
CER and WER divide Levenshtein edits by reference characters or whitespace
tokens. Numbers count multiset matches over reference numeric occurrences,
including dates, signs, dollar symbols and decimals. Fields count exact substring
hits over expected fields. Order requires every first occurrence in sequence.
Pages count pages with every field in its expected page over expected pages.
Cells count equal positions including blanks over reference cells. Shape checks
the ordered row widths. Substrings can overcount and these recall measures
do not penalize extra content. Time is a single in-process wall-clock sample
excluding fixture generation, parser worker startup and indexing. No per-case
memory measurement. Dashes mean inapplicable. Left is 449b7eb and right is current.

| Split / case | CER | WER | Numbers | Fields | Order | Pages | Cells | Shape | ms |
|---|---|---|---|---|---|---|---|---|---|
| dev native | 0/115 -> 0/115 | 0/17 -> 0/17 | 1/1 -> 1/1 | 3/3 -> 3/3 | true -> true | 0/1 -> 1/1 | - | - | 5.5 -> 5.9 |
| dev columns | 98/189 -> 0/189 | 14/28 -> 0/28 | 3/3 -> 3/3 | 6/6 -> 6/6 | false -> true | 0/1 -> 1/1 | - | - | 7.7 -> 8.3 |
| dev technical | 0/189 -> 0/189 | 0/28 -> 0/28 | 3/3 -> 3/3 | 6/6 -> 6/6 | true -> true | 0/2 -> 2/2 | - | - | 3.8 -> 12.4 |
| dev scan | 115/115 -> 0/115 | 17/17 -> 0/17 | 0/1 -> 1/1 | 0/3 -> 3/3 | false -> true | 0/1 -> 1/1 | - | - | 1.9 -> 307.4 |
| dev mixed | 116/189 -> 0/189 | 17/28 -> 0/28 | 2/3 -> 3/3 | 3/6 -> 6/6 | false -> true | 0/2 -> 2/2 | - | - | 2.4 -> 302.3 |
| dev image | 115/115 -> 0/115 | 17/17 -> 0/17 | 0/1 -> 1/1 | 0/3 -> 3/3 | false -> true | 0/1 -> 1/1 | - | - | 0 -> 199.7 |
| dev bordered | 44/44 -> 0/44 | 8/8 -> 0/8 | 0/5 -> 5/5 | 0/8 -> 8/8 | false -> true | 0/1 -> 1/1 | 0/9 -> 9/9 | false -> true | 2.1 -> 7.3 |
| dev borderless | 44/44 -> 0/44 | 8/8 -> 0/8 | 0/5 -> 5/5 | 0/8 -> 8/8 | false -> true | 0/1 -> 1/1 | 0/9 -> 9/9 | false -> true | 1.7 -> 3.9 |
| dev scan_table | 44/44 -> 0/44 | 8/8 -> 0/8 | 0/5 -> 5/5 | 0/8 -> 8/8 | false -> true | 0/1 -> 1/1 | 0/9 -> 0/9 | false -> false | 2.2 -> 472.1 |
| dev numbers | 28/28 -> 0/28 | 4/4 -> 0/4 | 0/3 -> 3/3 | 0/3 -> 3/3 | false -> true | 0/1 -> 1/1 | - | - | 1.9 -> 2.9 |
| held native | 0/115 -> 0/115 | 0/17 -> 0/17 | 1/1 -> 1/1 | 3/3 -> 3/3 | true -> true | 0/1 -> 1/1 | - | - | 7.4 -> 6.6 |
| held columns | 91/185 -> 91/185 | 14/28 -> 14/28 | 3/3 -> 3/3 | 6/6 -> 6/6 | false -> false | 0/1 -> 1/1 | - | - | 7.8 -> 7.5 |
| held technical | 0/185 -> 0/185 | 0/28 -> 0/28 | 3/3 -> 3/3 | 6/6 -> 6/6 | true -> true | 0/2 -> 2/2 | - | - | 7.7 -> 6.9 |
| held scan | 115/115 -> 0/115 | 17/17 -> 0/17 | 0/1 -> 1/1 | 0/3 -> 3/3 | false -> true | 0/1 -> 1/1 | - | - | 1.8 -> 296.8 |
| held mixed | 116/185 -> 0/185 | 17/28 -> 0/28 | 2/3 -> 3/3 | 3/6 -> 6/6 | false -> true | 0/2 -> 2/2 | - | - | 2.4 -> 261.9 |
| held image | 115/115 -> 0/115 | 17/17 -> 0/17 | 0/1 -> 1/1 | 0/3 -> 3/3 | false -> true | 0/1 -> 1/1 | - | - | 0 -> 221.7 |
| held bordered | 44/44 -> 0/44 | 8/8 -> 0/8 | 0/5 -> 5/5 | 0/8 -> 8/8 | false -> true | 0/1 -> 1/1 | 0/9 -> 9/9 | false -> true | 2.4 -> 7.3 |
| held borderless | 44/44 -> 0/44 | 8/8 -> 0/8 | 0/5 -> 5/5 | 0/8 -> 8/8 | false -> true | 0/1 -> 1/1 | 0/9 -> 9/9 | false -> true | 2.8 -> 4.3 |
| held scan_table | 44/44 -> 0/44 | 8/8 -> 0/8 | 0/5 -> 5/5 | 0/8 -> 8/8 | false -> true | 0/1 -> 1/1 | 0/9 -> 0/9 | false -> false | 1.7 -> 439 |
| held numbers | 28/28 -> 0/28 | 4/4 -> 0/4 | 0/3 -> 3/3 | 0/3 -> 3/3 | false -> true | 0/1 -> 1/1 | - | - | 3.7 -> 2.4 |

Blank and corrupt inputs were rejected correctly in both versions on each split
(2/2 each). Blank/corrupt times in ms were 1.2/0 to 1.9/0.1 on dev and
1.2/0 to 2/0.1 on held. Legacy image support was absent. Legacy scans, table
fixtures and standalone numbers produced no usable text. Both current scanned
tables returned partial status. The held-out columns interleaved despite full
field recall. Clean synthetic scans provide no estimate for noisy real pages.
