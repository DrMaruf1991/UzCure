"""Native route integration, real ORM/permission receipts with synthetic bytes.

This is a bounded isolated contract, not live clinical/native delivery proof.
"""
import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import MetaData, text
from starlette.responses import StreamingResponse

from app.core.managed_media_storage import CHUNK_BYTES, NativeMediaDescriptor
from app.core.registry_media_authority import exercise_content_fingerprint
from app.features.plan_generation.api import media_routes as routes
from app.models.exercise_library import ExerciseLibrary
from app.models.managed_media_object import ManagedMediaObject
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.source_permission import SourcePermissionResource, SourcePermissionGrant
from tests.unit.test_confirmed_plan_media import db as db_fixture, preview, MP4, SCOPE
from tests.fixture_schema import copy_tables, sqlite_portable

db = db_fixture

@pytest.fixture
def native(db, monkeypatch):
    metadata = MetaData()
    # Existing media fixture intentionally omits unrelated clinic tables.
    db.execute(text("CREATE TABLE IF NOT EXISTS clinics (id INTEGER PRIMARY KEY)"))
    db.commit()
    metadata.reflect(db.get_bind(), resolve_fks=False)
    for model in (ManagedMediaObject, ExerciseLibrary):
        # SQLite unit shape only: real PG uses the exact ARRAY definitions.
        sqlite_portable(copy_tables(metadata, model))
    metadata.create_all(db.get_bind())
    value = preview(db)
    asset = db.get(PlanGenerationMedia, value["asset_id"])
    resource = db.query(SourcePermissionResource).filter_by(content_sha256=asset.content_sha256).one()
    object_id = uuid4()
    descriptor = NativeMediaDescriptor(str(object_id), f"objects/{object_id.hex}/{asset.content_sha256}.bin",
        asset.content_sha256, len(MP4), "video/mp4", CHUNK_BYTES, (hashlib.sha256(MP4).hexdigest(),))
    obj = ManagedMediaObject.from_descriptor(descriptor, resource, created_by=7)
    row = ExerciseLibrary(exercise_id="route-synthetic", canonical_name="Recorded synthetic exercise",
        specialty="synthetic", instructions={"en":"Recorded instruction"}, is_active=True,
        approval_status="approved", video_status="verified", video_url="https://video.example/movie.mp4",
        video_content_sha256=asset.content_sha256)
    row.video_content_review = dict(status="approved", reviewed_by="synthetic-recorded-reviewer",
        reviewed_at=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat(), video_url=row.video_url,
        content_sha256=asset.content_sha256, exercise_fingerprint=exercise_content_fingerprint(row))
    db.add_all([obj,row])
    db.flush()
    asset.storage_kind="native"
    asset.content_base64=None
    asset.managed_object_id=obj.id
    asset.registry_exercise_id=row.exercise_id
    asset.registry_content_review=dict(row.video_content_review)
    db.commit()
    class Store:
        reads=0
        def iter_verified(self, actual, *, start, end):
            assert actual==descriptor
            assert not db.in_transaction(), "Database locks survived into filesystem read"
            self.reads += 1
            yield MP4[start:end+1]
    store=Store()
    @contextmanager
    def session():
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
    monkeypatch.setattr(routes,"native_store",lambda:store,raising=False)
    monkeypatch.setattr(routes,"native_authority_session",session,raising=False)
    return db, asset.id, descriptor, store, row

async def body(response):
    return b"".join([chunk async for chunk in response.body_iterator])

def test_native_route_serves_exact_range_without_inline_base64(native):
    db, asset_id, _, store, _ = native
    response=routes.read_content(db,job_id=SCOPE["job_id"],asset_id=asset_id,
        user=SimpleNamespace(id=7,role="doctor"),clinic_id=1,range_header="bytes=4-15")
    assert isinstance(response,StreamingResponse)
    assert response.status_code==206
    assert response.headers["content-range"]==f"bytes 4-15/{len(MP4)}"
    assert response.headers["cache-control"]=="private, no-store"
    assert asyncio.run(body(response))==MP4[4:16]
    assert store.reads==1


def test_native_head_checks_authority_without_bytes_or_preview_claim(native):
    db,asset_id,_,store,_=native
    response=routes.read_content(db,job_id=SCOPE["job_id"],asset_id=asset_id,
        user=SimpleNamespace(id=7,role="doctor"),clinic_id=1,range_header=None,head=True)
    assert response.status_code==200 and response.body==b""
    assert response.headers["content-length"]==str(len(MP4))
    assert store.reads==0
    assert db.get(PlanGenerationMedia,asset_id).previewed_at is None

@pytest.mark.parametrize("field,value",[("video_status","pending_review"),("is_active",False),
    ("approval_status","rejected"),("video_content_sha256","f"*64),
    ("instructions",{"en":"Changed source instruction"})])
def test_native_current_registry_withdrawal_blocks_before_io(native,field,value):
    db,asset_id,_,store,row=native
    setattr(row,field,value)
    db.commit()
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as error:
        routes.read_content(db,job_id=SCOPE["job_id"],asset_id=asset_id,
            user=SimpleNamespace(id=7,role="doctor"),clinic_id=1,range_header=None)
    assert error.value.status_code==404
    assert store.reads==0


def test_native_rights_revoked_during_read_emit_no_bytes(native):
    db,asset_id,_,store,_=native
    response=routes.read_content(db,job_id=SCOPE["job_id"],asset_id=asset_id,
        user=SimpleNamespace(id=7,role="doctor"),clinic_id=1,range_header="bytes=0-3")
    original=store.iter_verified
    def withdraw(descriptor,*,start,end):
        chunk=next(original(descriptor,start=start,end=end))
        from tests.unit.media_permission_fixture import media_actor
        from app.features.plan_generation.infrastructure.source_permission_repo import SourcePermissionRepository
        asset=db.get(PlanGenerationMedia,asset_id)
        resource=db.query(SourcePermissionResource).filter_by(content_sha256=asset.content_sha256).one()
        grant=db.query(SourcePermissionGrant).filter_by(resource_id=resource.id).one()
        with media_actor(900):
            SourcePermissionRepository(db).revoke(grant.id,expected_revision=grant.current_revision,
                reason_reference="synthetic source withdrawal during IO")
            db.commit()
        yield chunk
    store.iter_verified=withdraw
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as error:
        asyncio.run(body(response))
    assert error.value.status_code==403
    assert store.reads==1
    assert db.get(PlanGenerationMedia,asset_id).previewed_at is None
