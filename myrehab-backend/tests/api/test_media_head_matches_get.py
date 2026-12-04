"""HEAD on the native video-review content route refuses exactly as GET does.

Host-only form: the engine-only modules the route imports lazily are stubbed.
"""

from __future__ import annotations

import importlib.util
import sys
from contextlib import nullcontext
from types import ModuleType, SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import ARRAY
from sqlalchemy.dialects.postgresql import ARRAY as PG_ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles

# Host-only: tests.fixture_schema is an engine-overlay helper that the `world` fixture
# imports. Guarded so the stand-in and global sqlite compile hooks never leak into a
# session where the real module exists (the assembled tree).
_installed_stand_in = importlib.util.find_spec("tests.fixture_schema") is None
if _installed_stand_in:
    for _type in (ARRAY, PG_ARRAY, JSONB):
        compiles(_type, "sqlite")(lambda element, compiler, **kw: "JSON")
    _schema = ModuleType("tests.fixture_schema")
    _schema.create_tables = lambda engine, tables: [table.create(engine) for table in tables]
    sys.modules["tests.fixture_schema"] = _schema

from app.features.plan_generation.api import media_routes
from tests.api.test_registry_video_review_api import BASE, world as world_fixture
if _installed_stand_in:  # the import above is its only user; do not leave it for other files' collection
    sys.modules.pop("tests.fixture_schema", None)

world = world_fixture


def test_head_answers_like_get_when_storage_is_unavailable(world, monkeypatch):
    def unavailable():
        raise HTTPException(503, "Private native media storage is unavailable")

    catalogue = ModuleType("catalogue_media")
    catalogue.CatalogueMediaUnavailable = type("CatalogueMediaUnavailable", (Exception,), {})
    catalogue.review_playback_descriptor = lambda db, row, clinic_id: SimpleNamespace(
        content_size=1000, content_type="video/mp4"
    )
    delivery = ModuleType("native_media_delivery")
    delivery.verified_delivery = lambda *a, **k: (_ for _ in ()).throw(AssertionError("unreachable"))
    prefix = "app.features.plan_generation.infrastructure."
    monkeypatch.setitem(sys.modules, prefix + "catalogue_media", catalogue)
    monkeypatch.setitem(sys.modules, prefix + "native_media_delivery", delivery)
    monkeypatch.setattr(media_routes, "native_store", unavailable, raising=False)
    monkeypatch.setattr(media_routes, "native_authority_session", nullcontext, raising=False)

    url = f"{BASE}/NEURO_A_001/content"
    headers = {"Range": "bytes=0-9"}
    get = world.client.get(url, headers=headers)
    head = world.client.head(url, headers=headers)
    assert get.status_code == 503
    assert head.status_code == get.status_code
