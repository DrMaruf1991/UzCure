"""Unit tests for app.core.upload_safety (P1-004).

These tests cover the magic-byte signature validation in isolation —
no FastAPI, no DB.
"""
from __future__ import annotations

import io
import zipfile

import pytest

from app.core.upload_safety import (
    SignatureValidationError,
    validate_file_signature,
)


PDF_HEADER = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
PNG_HEADER = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR"
    b"\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00"
    b"\x1f\x15\xc4\x89"
)
JPEG_HEADER = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
PLAIN_TEXT = b"Hello, this is plain text.\nNothing special here.\n"


def _make_minimal_zip() -> bytes:
    """Build a real (smallest possible) ZIP archive libmagic will recognize."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("test.txt", "minimal docx-shaped content")
    return buf.getvalue()


ZIP_BYTES = _make_minimal_zip()


def test_pdf_with_pdf_content_type_passes():
    validate_file_signature(
        declared_content_type="application/pdf",
        file_bytes=PDF_HEADER,
        filename="test.pdf",
    )


def test_png_with_png_content_type_passes():
    validate_file_signature(
        declared_content_type="image/png",
        file_bytes=PNG_HEADER,
        filename="test.png",
    )


def test_jpeg_with_jpeg_content_type_passes():
    validate_file_signature(
        declared_content_type="image/jpeg",
        file_bytes=JPEG_HEADER,
        filename="test.jpg",
    )


def test_docx_zip_passes_with_docx_declared():
    validate_file_signature(
        declared_content_type=(
            "application/vnd.openxmlformats-officedocument."
            "wordprocessingml.document"
        ),
        file_bytes=ZIP_BYTES,
        filename="test.docx",
    )


def test_plain_text_passes_with_text_declared():
    validate_file_signature(
        declared_content_type="text/plain",
        file_bytes=PLAIN_TEXT,
        filename="test.txt",
    )


def test_png_with_pdf_declared_is_rejected():
    with pytest.raises(SignatureValidationError) as exc_info:
        validate_file_signature(
            declared_content_type="application/pdf",
            file_bytes=PNG_HEADER,
            filename="evil.pdf",
        )
    assert exc_info.value.declared == "application/pdf"
    assert exc_info.value.actual == "image/png"
    assert exc_info.value.filename == "evil.pdf"


def test_text_with_image_declared_is_rejected():
    with pytest.raises(SignatureValidationError):
        validate_file_signature(
            declared_content_type="image/jpeg",
            file_bytes=PLAIN_TEXT,
            filename="evil.jpg",
        )


def test_pdf_with_unsupported_content_type_is_rejected():
    with pytest.raises(SignatureValidationError):
        validate_file_signature(
            declared_content_type="application/x-executable",
            file_bytes=PDF_HEADER,
            filename="evil.exe",
        )


def test_empty_bytes_is_rejected():
    with pytest.raises(SignatureValidationError) as exc_info:
        validate_file_signature(
            declared_content_type="application/pdf",
            file_bytes=b"",
            filename="empty.pdf",
        )
    assert exc_info.value.actual == "empty"


def test_large_file_only_sniffs_first_4kib():
    big_pdf = PDF_HEADER + (b"a" * (1024 * 1024))
    validate_file_signature(
        declared_content_type="application/pdf",
        file_bytes=big_pdf,
        filename="big.pdf",
    )


def test_signature_error_str_repr():
    err = SignatureValidationError(
        declared="application/pdf", actual="image/png", filename="x.pdf",
    )
    msg = str(err)
    assert "application/pdf" in msg
    assert "image/png" in msg
    assert "x.pdf" in msg
