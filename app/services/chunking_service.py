"""
Text chunking service.

Splits a cleaned text string into overlapping chunks using
RecursiveCharacterTextSplitter from langchain-text-splitters.

The splitter tries to break text on paragraph boundaries first (\n\n),
then sentence boundaries (\n), then clause boundaries (. ), then word
boundaries ( ), and finally character boundaries as a last resort. This
priority order preserves semantic coherence within chunks.

Fixed mode counts characters. Advanced modes count MiniLM subwords.

Chunk minimum length:
    Chunks shorter than MIN_CHUNK_LENGTH characters after stripping
    are discarded. Short chunks (e.g. from table cells, headers, or
    repeated separator lines that survived cleaning) add noise to
    the vector store without providing meaningful retrieval signal.
"""

from collections.abc import Iterator
from typing import Any

from app.config.settings import Settings
from app.logging.logger import get_logger
from app.models.chunk import Chunk
from app.models.exceptions import EmptyDocumentError, FileTooLargeError
from app.vectorstore.tenant import build_chunk_id

logger = get_logger(__name__)

# Minimum chunk length in characters. Chunks shorter than this are dropped.
MIN_CHUNK_LENGTH = 20

# Separator priority order for RecursiveCharacterTextSplitter.
# The splitter tries each separator in order, preferring longer structural
# breaks over shorter ones.
SEPARATORS = ["\n\n", "\n", ". ", " ", ""]


def chunk_text(
    text: str,
    doc_id: str,
    user_id: str,
    source: str,
    chunk_size: int,
    chunk_overlap: int,
    min_length: int = MIN_CHUNK_LENGTH,
) -> list[Chunk]:
    """
    Split text into overlapping Chunk objects.

    Uses RecursiveCharacterTextSplitter to split the text, then wraps
    each text segment in a Chunk domain object with the appropriate
    metadata. Chunks shorter than MIN_CHUNK_LENGTH are discarded.

    Args:
        text:          Cleaned document text from the parser.
        doc_id:        Document identifier. Used to construct chunk_ids.
        user_id:       Tenant identifier. Stored on every chunk.
        source:        Original filename. Stored on every chunk.
        chunk_size:    Maximum characters per chunk (from settings).
        chunk_overlap: Character overlap between adjacent chunks (from settings).

    Returns:
        list[Chunk]: Non-empty list of Chunk objects without embeddings.
                     Embeddings are populated by EmbeddingService.

    Raises:
        EmptyDocumentError: If splitting produces zero usable chunks.
                            This can happen if the input text is very short
                            or consists entirely of short strings.
        ValueError:         If chunk_overlap >= chunk_size (caught by
                            validate_startup_config in M2 -- should not
                            reach here in production).
    """
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    if chunk_overlap >= chunk_size:
        raise ValueError(
            f"chunk_overlap ({chunk_overlap}) must be less than " f"chunk_size ({chunk_size})."
        )

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=SEPARATORS,
        length_function=len,
        is_separator_regex=False,
        add_start_index=False,
    )

    raw_chunks: list[str] = splitter.split_text(text)

    chunks: list[Chunk] = []
    discarded = 0

    for _, chunk_text_str in enumerate(raw_chunks):
        stripped = chunk_text_str.strip()
        if len(stripped) < min_length:
            discarded += 1
            continue

        chunks.append(
            Chunk(
                chunk_id=build_chunk_id(doc_id, len(chunks)),
                doc_id=doc_id,
                user_id=user_id,
                source=source,
                chunk_index=len(chunks),
                text=stripped,
            )
        )

    logger.debug(
        "text chunked",
        extra={
            "doc_id": doc_id,
            "user_id": user_id,
            "raw_chunks": len(raw_chunks),
            "usable_chunks": len(chunks),
            "discarded_chunks": discarded,
            "chunk_size": chunk_size,
            "chunk_overlap": chunk_overlap,
        },
    )

    if not chunks:
        raise EmptyDocumentError(
            f"Chunking '{source}' produced zero usable chunks from "
            f"{len(text)} characters of text. "
            "The document may contain only very short text segments."
        )

    return chunks


def passages(text: str, kind: str, s: Settings, model: Any) -> Iterator[str]:
    """Yield original text slices, including repeated table column labels."""
    tokenizer = model.tokenizer
    limit = min(s.PASSAGE_TOKENS, model.max_seq_length - tokenizer.num_special_tokens_to_add())
    if limit <= s.PASSAGE_OVERLAP:
        raise ValueError("Insufficient tokenizer budget")

    def offsets(value: str) -> list[tuple[int, int]]:
        return list(
            tokenizer(
                value,
                add_special_tokens=False,
                return_offsets_mapping=True,
                truncation=False,
                verbose=False,
            )["offset_mapping"]
        )

    def split(value: str) -> Iterator[str]:
        spans = offsets(value)
        start = 0
        while start < len(spans):
            end = min(start + limit, len(spans))
            left = spans[start][0] if start else 0
            if end < len(spans):
                for sep in ["\n\n", "\n", ". ", " "] if s.CHUNK_STRATEGY == "structure" else [" "]:
                    pos = value.rfind(sep, spans[start + limit // 2][0], spans[end][0])
                    if pos >= 0:
                        while end > start + 1 and spans[end - 1][0] > pos:
                            end -= 1
                        break
            while True:
                right = spans[end][0] if end < len(spans) else len(value)
                piece = value[left:right].strip()
                if len(offsets(piece)) <= limit:
                    break
                end -= 1
                if end <= start:
                    raise ValueError("Unsplittable passage")
            if piece:
                yield piece
            if end == len(spans):
                break
            start = max(start + 1, end - s.PASSAGE_OVERLAP)

    if kind != "table" or s.CHUNK_STRATEGY != "structure":
        yield from split(text)
        return
    header, *rows = text.splitlines()
    group = header
    for row in rows:
        if len(offsets(group + "\n" + row)) <= limit:
            group += "\n" + row
            continue
        if group != header:
            yield group
        group = header + "\n" + row
        if len(offsets(group)) > limit:
            raise FileTooLargeError("Table row and header exceed passage budget")
    if group != header or not rows:
        yield from split(group)
