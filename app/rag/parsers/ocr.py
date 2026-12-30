"""Bounded local OCR. Only pixels cross the Tesseract process boundary."""

import io
import os
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageOps

from app.config.settings import Settings
from app.models.exceptions import CorruptFileError, FileTooLargeError


def executable() -> str:
    return shutil.which("tesseract") or str(
        Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Tesseract-OCR" / "tesseract.exe"
    )


def recognize(image: Image.Image, settings: Settings) -> tuple[str, float | None]:
    if image.width * image.height > settings.MAX_IMAGE_PIXELS:
        raise FileTooLargeError("Image pixel budget exceeded")
    image = ImageOps.exif_transpose(image)
    if "A" in image.getbands():
        bg = Image.new("RGB", image.size, "white")
        bg.paste(image, mask=image.getchannel("A"))
        image = bg
    gray = ImageOps.autocontrast(ImageOps.grayscale(image))
    buf = io.BytesIO()
    gray.save(buf, "PNG")
    # Sparse mode can read isolated table cells when block segmentation finds nothing.
    for mode in ("6", "11"):
        try:
            result = subprocess.run(
                [
                    executable(),
                    "stdin",
                    "stdout",
                    "-l",
                    settings.OCR_LANGUAGE,
                    "--psm",
                    mode,
                    "tsv",
                ],
                input=buf.getvalue(),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=settings.OCR_TIMEOUT_SECONDS,
                check=True,
                env={**os.environ, "OMP_THREAD_LIMIT": "1"},
            )
        except subprocess.TimeoutExpired:
            raise FileTooLargeError("OCR time limit exceeded") from None
        except (OSError, subprocess.CalledProcessError):
            raise CorruptFileError("Local OCR unavailable or failed") from None
        if any(line.startswith(b"5\t") for line in result.stdout.splitlines()):
            break
    lines: dict[tuple[str, ...], list[str]] = {}
    confidence = []
    for line in result.stdout.decode("utf-8").splitlines()[1:]:
        fields = line.split("\t", 11)
        if len(fields) == 12 and fields[0] == "5" and fields[11].strip():
            lines.setdefault(tuple(fields[1:5]), []).append(fields[11])
            score = float(fields[10])
            if 0 <= score <= 100:
                confidence.append(score)
    return "\n".join(" ".join(words) for words in lines.values()), (
        round(sum(confidence) / len(confidence), 2) if confidence else None
    )
