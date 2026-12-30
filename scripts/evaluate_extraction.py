"""Small reference-driven extraction evaluation. No downloaded or user documents."""

import argparse
import io
import json
import logging
import re
import subprocess
import time
from collections import Counter

import pypdfium2 as pdfium
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas


def pdf(pages):
    out = io.BytesIO()
    c = Canvas(out, pagesize=(600, 800), invariant=1)
    for page in pages:
        if isinstance(page, bytes):
            c.drawImage(ImageReader(io.BytesIO(page)), 0, 0, 600, 800)
        else:
            for item in page:
                if len(item) == 4:
                    c.line(*item)
                else:
                    x, y, text = item
                    c.setFont("Helvetica", 14)
                    c.drawString(x, y, text)
        c.showPage()
    c.save()
    return out.getvalue()


def image(page, fmt="PNG"):
    out = io.BytesIO()
    with pdfium.PdfDocument(pdf([page])) as doc:
        bitmap = doc[0].render(scale=2)
        bitmap.to_pil().convert("RGB").save(out, format=fmt)
    return out.getvalue()


def fixtures(split):
    held = split == "held"
    station, channel = ("Summit", "482") if held else ("Harbor", "731")
    facts = [
        f"{station} emergency radio channel is {channel}.",
        "Inspect the antenna before departure.",
        "Report damage to the maintenance desk.",
    ]
    spec = ["Cooling system specifications", "Rated voltage 240 V.", "Flow rate 18.50 L/min."]
    if held:
        spec = ["Pump service requirements", "Rated voltage 120 V.", "Flow rate 26.75 L/min."]

    def lines(words):
        return [(40, 700 - i * 30, w) for i, w in enumerate(words)]

    scan = image(lines(facts))
    yield "native", pdf([lines(facts)]), [facts], []
    columns = lines(facts) + [(x + 270, y, t) for x, y, t in lines(spec)]
    yield "columns", pdf([columns]), [facts + spec], []
    yield "technical", pdf([lines(spec), lines(facts)]), [spec, facts], []
    yield "scan", pdf([scan]), [facts], []
    yield "mixed", pdf([lines(spec), scan]), [spec, facts], []
    yield "image", scan, [facts], []
    rows = [["Item", "Units", "Balance"], ["007", "14", "-$24.50"], ["008", "", "$10.00"]]
    if held:
        rows = [["Product", "Stock", "Cost"], ["092", "23", "-$51.40"], ["093", "", "$36.05"]]
    cells = [
        (55 + j * 155, 700 - i * 35, v)
        for i, row in enumerate(rows)
        for j, v in enumerate(row)
        if v
    ]
    grid = [(45, 725 - i * 35, 510, 725 - i * 35) for i in range(4)]
    grid += [(45 + i * 155, 620, 45 + i * 155, 725) for i in range(4)]
    fields = [[v for row in rows for v in row if v]]
    yield "bordered", pdf([cells + grid]), fields, rows
    yield "borderless", pdf([cells]), fields, rows
    yield "scan_table", pdf([image(cells + grid)]), fields, rows
    numbers = (
        ["2026-03-14", "ID 00071", "-$123.40"]
        if not held
        else ["2025-11-23", "ID 00083", "-$845.70"]
    )
    yield "numbers", pdf([lines(numbers)]), [numbers], []
    yield "blank", pdf([[]]), [], []
    yield "corrupt", b"%PDF-invalid", [], []


def distance(a, b):
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row = row, [i]
        for j, y in enumerate(b, 1):
            row.append(min(row[-1] + 1, last[j] + 1, last[j - 1] + (x != y)))
    return row[-1]


def norm(s):
    return " ".join(s.split())


def measure(pages, actual, rows, cells):
    expected = norm(" ".join(w for page in pages for w in page))
    text = norm(" ".join(actual.values()))

    def values(s):
        return Counter(re.findall(r"-?\$?\d+(?:[.-]\d+)*", s))

    nums = values(expected)
    fields = [w for p in pages for w in p]
    pos = [text.find(w) for w in fields]

    def fraction(n, d):
        return f"{n}/{d}" if d else None

    return dict(
        cer=fraction(distance(expected, text), len(expected)),
        wer=fraction(distance(expected.split(), text.split()), len(expected.split())),
        numbers=fraction(sum((nums & values(text)).values()), sum(nums.values())),
        fields=fraction(sum(i >= 0 for i in pos), len(pos)),
        order=all(i >= 0 for i in pos) and pos == sorted(pos) if fields else None,
        pages=fraction(
            sum(all(w in norm(actual.get(i, "")) for w in p) for i, p in enumerate(pages, 1)),
            len(pages),
        ),
        cells=fraction(
            sum(
                i < len(cells) and j < len(cells[i]) and cells[i][j] == v
                for i, r in enumerate(rows)
                for j, v in enumerate(r)
            ),
            sum(map(len, rows)),
        ),
        shape=list(map(len, rows)) == list(map(len, cells)) if rows else None,
    )


def main(split, baseline):
    logging.disable(logging.CRITICAL)
    if baseline:
        # Load only the fixed, reviewed historical parser, independent of the working tree.
        src = subprocess.check_output(
            [
                "git",
                "show",
                "449b7eb22fe3129b0628b7a1e6627106fca8cc3c:app/rag/parsers/pdf_parser.py",
            ]
        )
        legacy = {"__name__": "legacy_pdf"}
        exec(compile(src, "legacy_pdf", "exec"), legacy)
    else:
        from app.config.settings import Settings
        from app.rag.parsers.pdf_parser import extract

        settings = Settings(_env_file=None)
    for name, data, pages, rows in fixtures(split):
        start = time.perf_counter()
        actual, cells = {}, []
        try:
            if baseline:
                if name == "image":
                    status = "unsupported"
                else:
                    actual[0] = legacy["parse_pdf"](data, "fixture.pdf")
                    status = "complete"
            else:
                result = extract(data, "png" if name == "image" else "pdf", settings)
                status = result.status
                for page in result.pages:
                    parts = []
                    for element in page.elements:
                        if element.rows:
                            cells.extend(element.rows)
                            parts.extend(v for row in element.rows for v in row)
                        else:
                            parts.append(element.text)
                    actual[page.number] = " ".join(parts)
        except Exception as exc:
            status = type(exc).__name__
        ms = round(1000 * (time.perf_counter() - start), 1)
        print(
            json.dumps(
                dict(name=name, status=status, ms=ms, **measure(pages, actual, rows, cells))
            ),
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["dev", "held"], required=True)
    parser.add_argument("--baseline", action="store_true")
    args = parser.parse_args()
    main(args.split, args.baseline)
