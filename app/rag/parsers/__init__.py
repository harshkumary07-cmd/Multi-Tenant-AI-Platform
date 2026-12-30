"""
File-type-specific text extraction modules -- implemented in Module 5.

Modules:
    pdf_parser.py -- native layout, tables and selective local OCR
    csv_parser.py -- pandas parsing with column:value row serialisation

PDF and image ingestion preserves pages and elements. CSV produces row text.
Parsers raise domain exceptions on failure:
    CorruptFileError    -- PDF cannot be opened or parsed
    CSVParseError       -- CSV encoding or delimiter error
    EmptyDocumentError  -- no usable text after parsing
"""
