"""
Document Upload Endpoint
========================
Handles file uploads (PDF, DOCX, images) and extracts text for case history.
"""

import os
import asyncio
import logging
import unicodedata
from email.header import decode_header, make_header
from fastapi import APIRouter, UploadFile, File, Form, HTTPException, Depends
import tempfile
from datetime import datetime, timezone
from urllib.parse import unquote_to_bytes

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_clinic_id, require_verified_doctor
from app.api.deps.patient_access import assert_patient_access
from app.core.db_thread import db_in_thread
from app.core.messages import get_message, MessageKey
from app.db.database import get_db

# P1-004 / P1-005 upload safety — re-ported from NewMyRehab May branch (alembic v998)
import hashlib
from app.core.upload_safety import validate_file_signature, SignatureValidationError
from app.core.malware_scan import scan_bytes
from app.models.quarantined_upload import QuarantinedUpload
from app.models.clinical_document import ClinicalDocument

from app.schemas.responses import DocumentUploadResponse

router = APIRouter()

# E-05: File upload size limits to prevent DoS attacks
MAX_FILE_SIZE_MB = 10  # Maximum file size in MB
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024  # 10 MB
MAX_TOTAL_UPLOAD_MB = 50  # Maximum total upload size for multiple files
MAX_TOTAL_UPLOAD_BYTES = MAX_TOTAL_UPLOAD_MB * 1024 * 1024  # 50 MB

# MED-04 FIX: MIME type validation to prevent malicious file uploads
ALLOWED_MIME_TYPES = {
    "pdf": ["application/pdf"],
    "doc": ["application/msword"],
    "docx": ["application/vnd.openxmlformats-officedocument.wordprocessingml.document"],
    "txt": ["text/plain"],
    "jpg": ["image/jpeg"],
    "jpeg": ["image/jpeg"],
    "png": ["image/png"],
}
ALLOWED_DOCUMENT_KINDS = frozenset({"case", "lab", "imaging", "other"})


def normalize_upload_filename(filename: str | None) -> str:
    """Decode standards-compliant multipart filenames before validation.

    Different clients expose non-ASCII ``Content-Disposition`` filenames in
    different interoperable forms: RFC 2047 encoded words, RFC 5987
    ``charset''percent-encoded`` values, or UTF-8 bytes decoded as Latin-1 by an
    older multipart parser.  Extension and MIME validation must operate on the
    decoded filename, while path components and NULs are removed afterwards so
    decoding cannot weaken traversal protection.
    """

    value = (filename or "").strip().strip('"')
    if not value:
        return ""

    try:
        value = str(make_header(decode_header(value)))
    except (LookupError, UnicodeDecodeError, ValueError):
        # Preserve the original value and let the strict extension allow-list
        # reject it. Filename decoding must never become an acceptance bypass.
        pass

    if "''" in value:
        charset, encoded = value.split("''", 1)
        if charset.lower() in {"utf-8", "iso-8859-1"}:
            try:
                value = unquote_to_bytes(encoded).decode(charset)
            except (LookupError, UnicodeDecodeError, ValueError):
                pass

    # Repair the legacy parser form where raw UTF-8 header bytes were decoded
    # as Latin-1. ASCII names cannot change under this round-trip.
    for legacy_encoding in ("latin-1", "cp1252"):
        try:
            value = value.encode(legacy_encoding).decode("utf-8")
            break
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue

    value = unicodedata.normalize("NFC", value).replace("\x00", "")
    return value.replace("\\", "/").rsplit("/", 1)[-1]


def validate_mime_type(filename: str, content_type: str) -> bool:
    if not filename:
        return False
    ext = filename.split(".")[-1].lower()
    expected_mimes = ALLOWED_MIME_TYPES.get(ext)
    if expected_mimes is None:
        return False  # Unknown extension, reject for safety
    return content_type in expected_mimes


async def validate_file_size(file: UploadFile, max_size: int = MAX_FILE_SIZE_BYTES) -> bytes:
    """
    Validate file size before processing.
    Reads file in chunks to avoid memory issues with large files.
    """
    content = b""
    chunk_size = 1024 * 1024  # 1 MB chunks

    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        content += chunk
        if len(content) > max_size:
            raise HTTPException(
                status_code=413,
                detail=f"File too large. Maximum size is {max_size // (1024 * 1024)} MB",
            )

    # Reset file position for potential re-read
    await file.seek(0)
    return content


async def _enforce_upload_safety(
    *,
    content: bytes,
    declared_content_type: str,
    filename: str,
    user,
    db: Session,
) -> None:
    """Run signature validation + malware scan; quarantine on failure.

    P1-004 + P1-005 remediation (re-ported 2026-06 merge, alembic v998).
    Raises HTTPException on rejection; caller must NOT continue to text
    extraction.
    """
    user_id = getattr(user, "id", None)
    clinic_id = getattr(user, "clinic_id", None)
    sha256_hex = hashlib.sha256(content).hexdigest()

    def _quarantine(**verdict) -> None:
        # Runs in the threadpool: the upload routes await this on the loop.
        try:
            db.add(
                QuarantinedUpload(
                    uploaded_by_user_id=user_id,
                    clinic_id=clinic_id,
                    filename=filename,
                    declared_content_type=declared_content_type,
                    file_size_bytes=len(content),
                    sha256=sha256_hex,
                    **verdict,
                )
            )
            db.commit()
        except Exception:
            db.rollback()

    # Stage 1: magic-byte signature validation (P1-004)
    try:
        validate_file_signature(
            declared_content_type=declared_content_type,
            file_bytes=content,
            filename=filename,
        )
    except SignatureValidationError as e:
        actual = e.actual
        await db_in_thread(
            lambda: _quarantine(
                actual_content_type=actual,
                scan_verdict=("signature_mismatch" if actual != "empty" else "empty_file"),
                scan_signature=None,
            )
        )
        raise HTTPException(
            status_code=400,
            detail="File rejected by safety check (signature mismatch).",
        )

    # Stage 2: malware scan (P1-005, hash blacklist + optional ClamAV)
    scan_result = await scan_bytes(content)
    if not scan_result.clean:
        await db_in_thread(
            lambda: _quarantine(
                actual_content_type=None,
                scan_verdict=scan_result.verdict,
                scan_signature=scan_result.signature,
            )
        )
        if scan_result.verdict == "scan_unreachable":
            raise HTTPException(
                status_code=503,
                detail="Upload temporarily unavailable (safety scanner offline). Try again shortly.",
            )
        raise HTTPException(
            status_code=422,
            detail="File failed safety scan.",
        )


def extract_text_from_pdf(file_path: str) -> str:
    """Extract text from PDF file."""
    try:
        import fitz  # PyMuPDF

        doc = fitz.open(file_path)
        text = ""
        for page in doc:
            text += page.get_text()
        doc.close()
        return text.strip()
    except ImportError:
        logger.error("[Upload] PyMuPDF not installed")
        raise RuntimeError("PDF extraction unavailable: PyMuPDF not installed on server")
    except Exception as e:
        logger.error(f"PDF extraction failed: {e}", exc_info=True)
        raise RuntimeError(f"PDF extraction failed: {e}")


def extract_text_from_docx(file_path: str) -> str:
    """Extract text from DOCX file."""
    try:
        from docx import Document

        doc = Document(file_path)
        text = "\n".join([para.text for para in doc.paragraphs])
        return text.strip()
    except ImportError:
        logger.error("[Upload] python-docx not installed")
        raise RuntimeError("DOCX extraction unavailable: python-docx not installed")
    except Exception as e:
        logger.error(f"DOCX extraction failed: {e}", exc_info=True)
        raise RuntimeError(f"DOCX extraction failed: {e}")


def extract_text_from_image(file_path: str) -> str:
    """Extract text from image using OCR."""
    try:
        import pytesseract
        from PIL import Image

        image = Image.open(file_path)
        text = pytesseract.image_to_string(image, lang="rus+eng")
        return text.strip()
    except ImportError:
        logger.error("[Upload] pytesseract/PIL not installed")
        raise RuntimeError("Image OCR unavailable: pytesseract/pillow not installed")
    except Exception as e:
        logger.error(f"Image OCR failed: {e}", exc_info=True)
        raise RuntimeError(f"Image OCR failed: {e}")


def extract_text_from_txt(file_path: str) -> str:
    """Extract text from plain text file with tolerant decoding."""
    try:
        with open(file_path, "rb") as f:
            raw = f.read()
        try:
            return raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            return raw.decode("latin-1", errors="replace").strip()
    except Exception as e:
        logger.error(f"TXT extraction failed: {e}", exc_info=True)
        raise RuntimeError(f"TXT extraction failed: {e}")


logger = logging.getLogger(__name__)


async def _extract_text_async(file_ext: str, tmp_path: str) -> str:
    """Run CPU-bound text extraction in thread pool to avoid blocking event loop.

    PDF extraction (fitz) and OCR (pytesseract) are CPU-bound operations.
    Running them in the async handler blocks the entire event loop, stalling
    all other requests. This wrapper offloads to the default thread pool.
    """
    loop = asyncio.get_event_loop()

    if file_ext == "pdf":
        return await loop.run_in_executor(None, extract_text_from_pdf, tmp_path)
    elif file_ext in ["doc", "docx"]:
        return await loop.run_in_executor(None, extract_text_from_docx, tmp_path)
    elif file_ext in ["jpg", "jpeg", "png"]:
        return await loop.run_in_executor(None, extract_text_from_image, tmp_path)
    elif file_ext == "txt":
        return await loop.run_in_executor(None, extract_text_from_txt, tmp_path)
    return ""


@router.post("/upload-document", response_model=DocumentUploadResponse)
async def upload_document(
    file: UploadFile = File(...),
    patient_id: int = Form(..., ge=1),
    document_kind: str = Form("other"),
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Upload a document and extract text for case history generation.

    Supported formats:
    - PDF (.pdf)
    - Word (.doc, .docx)
    - Images (.jpg, .jpeg, .png)

    Returns:
    - extracted_text: Text content from the document
    - file_info: Metadata about the uploaded file
    """
    # Validate file type
    allowed_extensions = ["pdf", "doc", "docx", "txt", "jpg", "jpeg", "png"]
    # Decode the multipart filename before extension validation, then remove
    # both POSIX and Windows path components. os.path.basename alone does not
    # strip backslashes when the Linux production container receives them.
    safe_filename = normalize_upload_filename(file.filename)
    file_ext = safe_filename.split(".")[-1].lower() if safe_filename else ""

    if file_ext not in allowed_extensions:
        raise HTTPException(
            status_code=400,
            detail=f"File type not supported. Allowed: {', '.join(allowed_extensions)}",
        )

    # MED-04: Validate MIME type matches extension (prevent content-type spoofing)
    # Reject when Content-Type is absent — omitting it must not bypass MIME validation.
    if not file.content_type:
        raise HTTPException(
            status_code=422, detail="Content-Type header is required for file uploads"
        )
    if not validate_mime_type(safe_filename, file.content_type):
        raise HTTPException(
            status_code=400,
            detail=f"File content type '{file.content_type}' does not match extension '.{file_ext}'",
        )

    normalized_kind = document_kind.strip().lower()
    if normalized_kind not in ALLOWED_DOCUMENT_KINDS:
        raise HTTPException(status_code=422, detail="Unsupported clinical document kind")

    # The document is patient context, so it must be bound to an assigned
    # patient before any PHI is extracted or persisted. A free-floating upload
    # cannot later prove which case it grounded.
    await db_in_thread(lambda: assert_patient_access(db, current_user, patient_id, clinic_id))

    # E-05: Validate file size before processing
    try:
        content = await validate_file_size(file)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail=get_message(MessageKey.FILE_READ_ERROR))

    # P1-004 / P1-005: signature validation + malware scan (closes the
    # magic-byte TODO; quarantines rejected files)
    await _enforce_upload_safety(
        content=content,
        declared_content_type=file.content_type or "",
        filename=safe_filename,
        user=current_user,
        db=db,
    )

    sha256_hex = hashlib.sha256(content).hexdigest()

    def _stored_copy():
        return (
            db.query(ClinicalDocument)
            .filter(
                ClinicalDocument.patient_id == patient_id,
                ClinicalDocument.clinic_id == clinic_id,
                ClinicalDocument.sha256 == sha256_hex,
            )
            .first()
        )

    existing = await db_in_thread(_stored_copy)
    if existing is not None:
        return {
            "status": "success",
            "document_id": existing.id,
            "filename": existing.original_filename,
            "file_type": file_ext,
            "file_size": existing.file_size_bytes,
            "extracted_text": existing.extracted_text,
            "extraction_method": existing.extraction_method,
            "uploaded_at": (existing.created_at.isoformat() if existing.created_at else None),
        }

    # Save to temp file
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=f".{file_ext}") as tmp:
            tmp.write(content)
            tmp_path = tmp.name

        # Extract text based on file type (runs in thread pool).
        try:
            extracted_text = await _extract_text_async(file_ext, tmp_path)
        except RuntimeError as extract_err:
            raise HTTPException(
                status_code=422,
                detail={"status": "extraction_failed", "error": str(extract_err)},
            )

        if not extracted_text.strip():
            raise HTTPException(
                status_code=422,
                detail={
                    "status": "extraction_failed",
                    "error": "No readable text was extracted",
                },
            )

        extraction_method = "ocr" if file_ext in ["jpg", "jpeg", "png"] else "text_extraction"

        def _save() -> int:
            record = ClinicalDocument(
                patient_id=patient_id,
                clinic_id=clinic_id,
                uploaded_by_user_id=current_user.id,
                document_kind=normalized_kind,
                original_filename=safe_filename,
                content_type=file.content_type,
                file_size_bytes=len(content),
                sha256=sha256_hex,
                extraction_method=extraction_method,
                extracted_text=extracted_text,
            )
            db.add(record)
            try:
                db.flush()
                db.commit()
            except IntegrityError:
                # A concurrent identical upload lost the unique-key race. Return
                # the winner instead of creating a duplicate or surfacing a 500.
                db.rollback()
                record = _stored_copy()
                if record is None:
                    raise
            return record.id

        document_id = await db_in_thread(_save)

        return {
            "status": "success",
            "document_id": document_id,
            "filename": file.filename,
            "file_type": file_ext,
            "file_size": len(content),
            "extracted_text": extracted_text,
            "extraction_method": extraction_method,
            "uploaded_at": datetime.now(timezone.utc).isoformat(),
        }

    except HTTPException:
        raise
    except Exception:
        await db_in_thread(db.rollback)
        raise HTTPException(
            status_code=500,
            detail="Error processing uploaded file",  # P2-10: sanitized
        )
    finally:
        if "tmp_path" in locals() and os.path.exists(tmp_path):
            os.unlink(tmp_path)


@router.post("/upload-multiple", response_model=DocumentUploadResponse)
async def upload_multiple_documents(
    files: list[UploadFile] = File(...),
    patient_id: int = Form(..., ge=1),
    document_kind: str = Form("other"),
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Upload multiple documents and extract text from all.
    SECURED: Added file size, extension, and MIME validation.
    """
    # SECURITY FIX: Limit number of files
    if len(files) > 10:
        raise HTTPException(status_code=400, detail=get_message(MessageKey.MAX_FILES_EXCEEDED))

    await db_in_thread(lambda: assert_patient_access(db, current_user, patient_id, clinic_id))

    # Reject an oversized batch before persisting any member. Each file is
    # rewound so the single-document pipeline below remains the one authority
    # for MIME, signature, malware, extraction and provenance.
    total_size = 0
    for file in files:
        total_size += len(await validate_file_size(file))
        await file.seek(0)
        if total_size > MAX_TOTAL_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"Total upload size exceeds {MAX_TOTAL_UPLOAD_MB} MB limit",
            )

    results = []
    combined_text = ""

    for file in files:
        try:
            result = await upload_document(
                file=file,
                patient_id=patient_id,
                document_kind=document_kind,
                current_user=current_user,
                db=db,
                clinic_id=clinic_id,
            )
            extracted_text = str(result.get("extracted_text") or "")
            results.append(
                {
                    "filename": result.get("filename"),
                    "status": "success",
                    "document_id": result.get("document_id"),
                    "text_length": len(extracted_text),
                    "extraction_method": result.get("extraction_method"),
                }
            )

            if extracted_text:
                combined_text += f"\n\n--- From {file.filename} ---\n{extracted_text}"

        except HTTPException as exc:
            if exc.status_code == 503:
                raise
            results.append({"filename": file.filename, "status": "error", "error": str(exc.detail)})
        except Exception:
            results.append(
                {
                    "filename": file.filename,
                    "status": "error",
                    "error": "File processing failed",
                }
            )

    return {
        "status": ("success" if all(r["status"] == "success" for r in results) else "partial"),
        "files_processed": len(files),
        "file_results": results,
        "combined_text": combined_text.strip(),
    }
