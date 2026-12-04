import io
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.endpoints.document_upload import normalize_upload_filename, upload_document


class FakeUploadFile:
    def __init__(self, filename: str, content_type: str, payload: bytes) -> None:
        self.filename = filename
        self.content_type = content_type
        self._buf = io.BytesIO(payload)

    async def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)

    async def seek(self, offset: int) -> int:
        return self._buf.seek(offset)


class RecordingDb:
    def __init__(self) -> None:
        self.added: list[object] = []
        self.flush_count = 0
        self.commit_count = 0

    class _EmptyQuery:
        def filter(self, *_: object) -> "RecordingDb._EmptyQuery":
            return self

        def first(self) -> None:
            return None

    def query(self, *_: object) -> "RecordingDb._EmptyQuery":
        return self._EmptyQuery()

    def add(self, value: object) -> None:
        if getattr(value, "id", None) is None:
            value.id = 73
        self.added.append(value)

    def flush(self) -> None:
        self.flush_count += 1

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        return None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "utf-8''%D0%A0%D0%B0%D0%B8%D0%BC%D0%BD%D0%B0%D0%B7%D0%B0%D1%80%D0%BE%D0%B2.docx",
            "Раимназаров.docx",
        ),
        ("Ð Ð°Ð¸Ð¼Ð½Ð°Ð·Ð°Ñ€Ð¾Ð².docx", "Раимназаров.docx"),
        (r"..\..\clinical\case.docx", "case.docx"),
        ("../../clinical/case.docx", "case.docx"),
    ],
)
def test_normalize_upload_filename_interoperability_and_traversal(
    raw: str, expected: str
) -> None:
    assert normalize_upload_filename(raw) == expected


@pytest.mark.asyncio
async def test_upload_document_rejects_unsupported_extension() -> None:
    file_obj = FakeUploadFile(
        filename="payload.exe",
        content_type="application/octet-stream",
        payload=b"fake",
    )

    with pytest.raises(HTTPException) as exc:
        await upload_document(file=file_obj, current_user={"id": 1})

    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_upload_document_runtime_error_returns_422(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _raise_runtime_error(file_ext: str, tmp_path: str) -> str:
        raise RuntimeError("ocr dependency missing")

    monkeypatch.setattr(
        "app.api.endpoints.document_upload._extract_text_async", _raise_runtime_error
    )
    monkeypatch.setattr(
        "app.api.endpoints.document_upload.assert_patient_access", lambda *_: None
    )

    async def _allow_upload(**_: object) -> None:
        return None

    monkeypatch.setattr(
        "app.api.endpoints.document_upload._enforce_upload_safety", _allow_upload
    )

    file_obj = FakeUploadFile(
        filename="scan.pdf",
        content_type="application/pdf",
        payload=b"%PDF-1.4\n",
    )

    with pytest.raises(HTTPException) as exc:
        await upload_document(
            file=file_obj,
            patient_id=12,
            document_kind="case",
            current_user=SimpleNamespace(id=1),
            db=RecordingDb(),
            clinic_id=7,
        )

    assert exc.value.status_code == 422


@pytest.mark.asyncio
async def test_upload_document_persists_traceable_document_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _allow_upload(**_: object) -> None:
        return None

    async def _extract_text(file_ext: str, tmp_path: str) -> str:
        assert file_ext == "docx"
        assert tmp_path.endswith(".docx")
        return "Complete clinical history"

    monkeypatch.setattr(
        "app.api.endpoints.document_upload._enforce_upload_safety", _allow_upload
    )
    monkeypatch.setattr(
        "app.api.endpoints.document_upload._extract_text_async", _extract_text
    )
    monkeypatch.setattr(
        "app.api.endpoints.document_upload.assert_patient_access", lambda *_: None
    )

    db = RecordingDb()
    result = await upload_document(
        file=FakeUploadFile(
            filename="case-history.docx",
            content_type=(
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            ),
            payload=b"PK\x03\x04fixture",
        ),
        patient_id=12,
        document_kind="case",
        current_user=SimpleNamespace(id=41, clinic_id=7),
        db=db,
        clinic_id=7,
    )

    assert result["document_id"] is not None
    assert db.flush_count == 1
    assert db.commit_count == 1
    assert len(db.added) == 1


@pytest.mark.asyncio
async def test_upload_document_accepts_rfc2047_unicode_filename(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Accept the encoded fallback emitted by standards-compliant multipart clients.

    Live production reproduction: .NET HttpClient sends both ``filename=`` as
    RFC 2047 and ``filename*=utf-8''...``.  The multipart parser exposes the
    encoded fallback as ``UploadFile.filename``; treating that value literally
    loses the .docx suffix and rejects a valid Uzbek Cyrillic filename.
    """

    async def _allow_upload(**_: object) -> None:
        return None

    async def _extract_text(file_ext: str, tmp_path: str) -> str:
        assert file_ext == "docx"
        return "Complete clinical history"

    monkeypatch.setattr(
        "app.api.endpoints.document_upload._enforce_upload_safety", _allow_upload
    )
    monkeypatch.setattr(
        "app.api.endpoints.document_upload._extract_text_async", _extract_text
    )
    monkeypatch.setattr(
        "app.api.endpoints.document_upload.assert_patient_access", lambda *_: None
    )

    encoded_filename = (
        "=?utf-8?B?0KDQsNC40LzQvdCw0LfQsNGA0L7Qsl/QkF/Qs9C10LzQvtGA0YDQsNCz"
        "0LjQul/QuNC90YHRg9C70YzRgl8xOTkyLmRvY3g=?="
    )
    db = RecordingDb()
    result = await upload_document(
        file=FakeUploadFile(
            filename=encoded_filename,
            content_type=(
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            ),
            payload=b"PK\x03\x04fixture",
        ),
        patient_id=172,
        document_kind="case",
        current_user=SimpleNamespace(id=41),
        db=db,
        clinic_id=7,
    )

    assert result["document_id"] == 73
    assert db.added[0].original_filename == (
        "Раимназаров_А_геморрагик_инсульт_1992.docx"
    )
