"""Validate and store one doctor↔patient chat attachment.

The type is decided by the file's own signature. The client's Content-Type
header is never consulted, and the extension must agree with the bytes.
"""

from __future__ import annotations

import contextlib
import re
import uuid
from dataclasses import dataclass

from fastapi import UploadFile

from app.core.exception_handler import AppException
from app.core.messages import MessageKey
from app.core.storage import StorageUnavailable, upload_dir

MB = 1024 * 1024
MAX_BYTES = {"image": 10 * MB, "file": 25 * MB, "video": 50 * MB}
TYPES = {
    "jpg": ("image", "image/jpeg"),
    "jpeg": ("image", "image/jpeg"),
    "png": ("image", "image/png"),
    "webp": ("image", "image/webp"),
    "pdf": ("file", "application/pdf"),
    "doc": ("file", "application/msword"),
    "docx": ("file", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "mp4": ("video", "video/mp4"),
    "mov": ("video", "video/quicktime"),
}

# C0 controls + DEL, plus the Unicode bidi formatting characters (LRM/RLM,
# LRE/RLE/PDF/LRO/RLO, LRI/RLI/FSI/PDI). Without the latter, U+202E (RLO)
# survives into attachment_name and from there into the Content-Disposition
# filename -- the classic right-to-left-override spoof, e.g. a name that
# reads "report<RLO>gnp.exe" and displays as "reportexe.png".
_BIDI_CODEPOINTS = (
    0x200E,
    0x200F,
    0x202A,
    0x202B,
    0x202C,
    0x202D,
    0x202E,
    0x2066,
    0x2067,
    0x2068,
    0x2069,
)
_CONTROL_CHARS = re.compile("[\\x00-\\x1f\\x7f" + "".join(chr(cp) for cp in _BIDI_CODEPOINTS) + "]")


@dataclass(frozen=True)
class SavedAttachment:
    path: str  # server-generated name inside upload_dir("chat", doctor_patient_id)
    name: str  # the client's original name, for display only
    size: int
    mime: str
    kind: str  # "image" | "file" | "video"


def signature_matches(ext: str, head: bytes) -> bool:
    if ext in ("jpg", "jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == "png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == "webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext == "pdf":
        return head.startswith(b"%PDF-")
    if ext == "doc":
        return head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    if ext == "docx":
        return head.startswith(b"PK\x03\x04")
    return head[4:8] == b"ftyp"  # mp4 and mov are both ISO base media files


def _safe_display_name(name: str) -> str:
    """Strip NUL/control characters before the name ever reaches the DB.

    A raw "a\\x00.png" validates and writes to disk fine as-is, then fails at
    Task 3's INSERT with psycopg2's "A string literal cannot contain NUL
    (0x00) characters" -- a 500, plus an orphaned file on the volume that no
    DB row references. This is the one boundary every caller crosses, so it
    is sanitized here rather than in every caller.
    """
    return _CONTROL_CHARS.sub("", name)[-255:]


def _unlink_quietly(path) -> None:
    """Best-effort cleanup. A failed unlink must never replace the real error."""
    with contextlib.suppress(OSError):
        path.unlink(missing_ok=True)


def save_attachment(upload: UploadFile, doctor_patient_id: int) -> SavedAttachment:
    name = (upload.filename or "").strip()
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in TYPES:
        raise AppException(status_code=415, message_key=MessageKey.CHAT_ATTACHMENT_TYPE_NOT_ALLOWED)
    kind, mime = TYPES[ext]
    limit = MAX_BYTES[kind]
    try:
        target = upload_dir("chat", doctor_patient_id) / f"{uuid.uuid4().hex}.{ext}"
    except StorageUnavailable as exc:
        raise AppException(
            status_code=503, message_key=MessageKey.CHAT_ATTACHMENT_STORAGE_UNAVAILABLE
        ) from exc

    size, head = 0, b""
    try:
        with target.open("wb") as out:
            while chunk := upload.file.read(MB):
                size += len(chunk)
                if size > limit:
                    raise AppException(
                        status_code=413,
                        message_key=MessageKey.CHAT_ATTACHMENT_TOO_LARGE,
                        details=[{"kind": kind, "max_bytes": limit}],
                    )
                head += chunk[: max(0, 16 - len(head))]
                out.write(chunk)
        if not signature_matches(ext, head):
            raise AppException(
                status_code=415, message_key=MessageKey.CHAT_ATTACHMENT_TYPE_NOT_ALLOWED
            )
    except AppException:
        _unlink_quietly(target)
        raise
    except OSError as exc:
        # ENOSPC / EROFS / EDQUOT from target.open() or out.write() -- the
        # realistic storage failures -- get the same 503 as an unwritable
        # upload_dir(), instead of falling through to a generic 500.
        _unlink_quietly(target)
        raise AppException(
            status_code=503, message_key=MessageKey.CHAT_ATTACHMENT_STORAGE_UNAVAILABLE
        ) from exc
    except BaseException:
        _unlink_quietly(target)
        raise
    return SavedAttachment(
        path=target.name, name=_safe_display_name(name), size=size, mime=mime, kind=kind
    )
