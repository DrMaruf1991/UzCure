"""Native metadata is exact immutable identity, never a source permission grant."""

from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.core.managed_media_storage import CHUNK_BYTES, NativeMediaDescriptor
from app.models.managed_media_object import ManagedMediaObject


def descriptor():
    identity = uuid4()
    return NativeMediaDescriptor(str(identity), f"objects/{identity.hex}/{'a'*64}.bin",
                                "a"*64, 5, "video/mp4", CHUNK_BYTES, ("b"*64,))


def resource(**changes):
    return SimpleNamespace(**{
        "id": str(uuid4()), "scope_key": "clinic:7", "clinic_id": 7,
        "resource_version": "measured-v1", "source_uri_sha256": "c"*64,
        "content_sha256": "a"*64, **changes,
    })


def test_native_object_round_trips_exact_server_descriptor_without_clinical_identity():
    item = descriptor()
    row = ManagedMediaObject.from_descriptor(item, resource(), created_by=9)
    assert row.to_descriptor() == item
    assert row.scope_key == "clinic:7" and row.clinic_id == 7
    assert row.created_by == 9 and row.worker_id is None
    assert "patient_id" not in row.__table__.columns and "job_id" not in row.__table__.columns


def test_case_worker_identity_is_recorded_without_fabricated_doctor_or_patient():
    row = ManagedMediaObject.from_descriptor(descriptor(), resource(), worker_id="worker-1", worker_attempt=2)
    assert row.created_by is None and row.worker_id == "worker-1" and row.worker_attempt == 2


@pytest.mark.parametrize("changes", [
    {"content_sha256": "d"*64}, {"resource_version": None}, {"source_uri_sha256": None},
    {"scope_key": "public", "clinic_id": 7}, {"scope_key": "clinic:8", "clinic_id": 7},
])
def test_native_metadata_cannot_change_resource_identity(changes):
    with pytest.raises(ValueError):
        ManagedMediaObject.from_descriptor(descriptor(), resource(**changes), created_by=9)


@pytest.mark.parametrize("actors", [{}, {"created_by": 9, "worker_id": "w", "worker_attempt": 1},
                                    {"worker_id": "w"}, {"created_by": True}])
def test_native_metadata_requires_one_explicit_server_actor(actors):
    with pytest.raises(ValueError):
        ManagedMediaObject.from_descriptor(descriptor(), resource(), **actors)


def test_public_metadata_is_not_public_authority_and_unbound_resource_needs_repository_admission():
    row = ManagedMediaObject.from_descriptor(
        descriptor(), resource(scope_key="public", clinic_id=None, content_sha256=None), created_by=9,
    )
    assert row.scope_key == "public" and row.clinic_id is None
    assert not hasattr(row, "approved") and not hasattr(row, "legal_permission")


def test_forged_storage_descriptor_is_rejected():
    with pytest.raises(ValueError):
        ManagedMediaObject.from_descriptor(replace(descriptor(), storage_key="../escape"), resource(), created_by=9)
