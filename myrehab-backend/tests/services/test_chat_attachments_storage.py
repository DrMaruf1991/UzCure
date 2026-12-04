import io

import pytest
from fastapi import UploadFile

from app.core.config import settings
from app.core.exception_handler import AppException
from app.services import chat_attachments
from app.services.chat_attachments import save_attachment

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
JPG = b"\xff\xd8\xff" + b"\0" * 32
WEBP = b"RIFF" + b"\0\0\0\0" + b"WEBP" + b"\0" * 20
PDF = b"%PDF-1.7\n" + b"\0" * 32
DOC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 32
DOCX = b"PK\x03\x04" + b"\0" * 32
MP4 = b"\0\0\0\x18ftypmp42" + b"\0" * 32
MOV = b"\0\0\0\x14ftypqt  " + b"\0" * 32


@pytest.fixture(autouse=True)
def _upload_root(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "UPLOAD_ROOT", str(tmp_path))


def _upload(name, data):
    return UploadFile(file=io.BytesIO(data), filename=name)


def _stored(tmp_path):
    folder = tmp_path / "chat" / "7"
    return list(folder.iterdir()) if folder.exists() else []


@pytest.mark.parametrize("name,data,kind,mime", [
    ("scan.png", PNG, "image", "image/png"),
    ("photo.jpg", JPG, "image", "image/jpeg"),
    ("photo.jpeg", JPG, "image", "image/jpeg"),
    ("icon.webp", WEBP, "image", "image/webp"),
    ("report.pdf", PDF, "file", "application/pdf"),
    ("legacy.doc", DOC, "file", "application/msword"),
    ("modern.docx", DOCX, "file", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ("clip.MP4", MP4, "video", "video/mp4"),
    ("movie.mov", MOV, "video", "video/quicktime"),
])
def test_allowed_types_are_stored_under_a_server_name(tmp_path, name, data, kind, mime):
    saved = save_attachment(_upload(name, data), 7)
    assert (saved.kind, saved.mime, saved.size, saved.name) == (kind, mime, len(data), name)
    assert saved.path != name
    assert (tmp_path / "chat" / "7" / saved.path).read_bytes() == data


def test_extension_must_agree_with_the_bytes(tmp_path):
    with pytest.raises(AppException) as exc:
        save_attachment(_upload("photo.png", PDF), 7)
    assert exc.value.status_code == 415
    assert exc.value.code == "CHAT_ATTACHMENT_TYPE_NOT_ALLOWED"
    assert _stored(tmp_path) == []


def test_unlisted_extension_is_refused():
    with pytest.raises(AppException) as exc:
        save_attachment(_upload("setup.exe", b"MZ" + b"\0" * 32), 7)
    assert exc.value.status_code == 415


def test_empty_file_is_refused(tmp_path):
    with pytest.raises(AppException) as exc:
        save_attachment(_upload("empty.png", b""), 7)
    assert exc.value.status_code == 415
    assert exc.value.code == "CHAT_ATTACHMENT_TYPE_NOT_ALLOWED"
    assert _stored(tmp_path) == []


def test_over_the_limit_is_413_and_leaves_nothing_behind(tmp_path, monkeypatch):
    monkeypatch.setitem(chat_attachments.MAX_BYTES, "image", 64)
    with pytest.raises(AppException) as exc:
        save_attachment(_upload("big.png", PNG + b"\0" * 100), 7)
    assert exc.value.status_code == 413
    assert exc.value.details == [{"kind": "image", "max_bytes": 64}]
    assert _stored(tmp_path) == []


def test_storage_write_failure_is_503_and_leaves_nothing_behind(tmp_path, monkeypatch):
    # F1: an OSError from target.open()/out.write() -- ENOSPC/EROFS/EDQUOT in
    # production -- must map to the same 503 an unwritable upload_dir() gets,
    # never fall through to a generic 500. Simulated with the error itself: a
    # chmod-0o500 directory is still writable for root and on Windows, so the
    # earlier simulation passed or failed by the account that ran it.
    import errno
    from pathlib import Path

    real_open = Path.open

    def full_disk(self, mode="r", *args, **kwargs):
        if "w" in mode and self.parent.name == "7" and self.parent.parent.name == "chat":
            raise OSError(errno.ENOSPC, "No space left on device", str(self))
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", full_disk)
    with pytest.raises(AppException) as exc:
        save_attachment(_upload("scan.png", PNG), 7)
    assert exc.value.status_code == 503
    assert exc.value.code == "CHAT_ATTACHMENT_STORAGE_UNAVAILABLE"
    assert _stored(tmp_path) == []


def test_control_characters_are_stripped_from_the_display_name():
    # F2: NUL/control bytes in the client's filename must never reach the DB.
    saved = save_attachment(_upload("a\x00\n.png", PNG), 7)
    assert saved.name == "a.png"


def test_bidi_override_is_stripped_from_the_display_name():
    # The RLO filename-spoof trick: U+202E (RIGHT-TO-LEFT OVERRIDE) flips the
    # reading order of what follows it, so a name built as "report" + RLO +
    # "gnp.png" *displays* as "reportexe.png" while the real extension
    # (checked against the file's bytes elsewhere in this module) is still
    # ".png". Built via chr() rather than a literal escape so this source
    # file itself never carries the raw bidi character. Stripped here so it
    # never reaches attachment_name and from there the Content-Disposition
    # header.
    rlo = chr(0x202E)
    saved = save_attachment(_upload(f"report{rlo}gnp.png", PNG), 7)
    assert saved.name == "reportgnp.png"
    assert rlo not in saved.name
