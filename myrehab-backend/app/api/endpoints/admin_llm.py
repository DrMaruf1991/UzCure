"""Admin LLM provider configuration endpoints.

CRUD over `llm_provider_configs` plus a live "fetch upstream models" proxy
so the admin UI can populate model dropdowns from each provider's own
catalogue without anyone hardcoding model IDs in code/env.

Mounted at `/api/admin/llm/providers`.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.core.db_thread import db_in_thread
from app.db.database import get_db
from app.services.admin_audit import record_admin_action
from app.features.plan_generation.infrastructure import llm_factory
from app.models.llm_provider_config import LlmProviderConfig

logger = logging.getLogger(__name__)
router = APIRouter()


# ── Schemas ────────────────────────────────────────────────────────────────


class ProviderResponse(BaseModel):
    name: str
    display_name: str
    default_model: str
    base_url: Optional[str] = None
    is_enabled: bool
    priority: int
    has_api_key: bool
    extra_config: Optional[dict[str, Any]] = None
    created_at: str
    updated_at: str


class ProviderUpsertRequest(BaseModel):
    display_name: str = Field(..., min_length=1, max_length=100)
    default_model: str = Field(..., min_length=1, max_length=100)
    api_key: Optional[str] = Field(
        default=None,
        description="Plaintext key — encrypted at write time. Omit to keep existing.",
    )
    base_url: Optional[str] = Field(default=None, max_length=255)
    is_enabled: bool = True
    priority: int = Field(default=100, ge=1, le=1000)
    extra_config: Optional[dict[str, Any]] = None


class ProviderListResponse(BaseModel):
    providers: list[ProviderResponse]


class ModelOption(BaseModel):
    id: str
    display_name: Optional[str] = None
    description: Optional[str] = None


class ProviderModelsResponse(BaseModel):
    provider: str
    models: list[ModelOption]


# ── Helpers ────────────────────────────────────────────────────────────────


# "deepseek" removed 2026-07-27 (owner decision). Admins must not be able to
# re-add a provider the clinical chain no longer builds — configuring one here
# would look like it worked and silently do nothing.
_KNOWN_PROVIDERS = {"anthropic", "openai", "gemini"}


def _row_to_response(row: LlmProviderConfig) -> ProviderResponse:
    return ProviderResponse(
        name=row.name,
        display_name=row.display_name,
        default_model=row.default_model,
        base_url=row.base_url,
        is_enabled=row.is_enabled,
        priority=row.priority,
        has_api_key=bool(row.api_key_encrypted),
        extra_config=row.extra_config,
        created_at=row.created_at.isoformat() if row.created_at else "",
        updated_at=row.updated_at.isoformat() if row.updated_at else "",
    )


def _resolve_api_key(db: Session, name: str) -> str:
    """Return the decrypted key for `name`, or raise 404 if absent."""
    row = db.query(LlmProviderConfig).filter(LlmProviderConfig.name == name).first()
    if row is None or not row.api_key_encrypted:
        raise HTTPException(
            status_code=400,
            detail=f"Provider {name!r} has no API key configured",
        )
    return row.api_key_encrypted  # already decrypted by EncryptedString


# ── CRUD ───────────────────────────────────────────────────────────────────


@router.get("", response_model=ProviderListResponse)
def list_providers(
    _: object = Depends(require_admin()),
    db: Session = Depends(get_db),
) -> ProviderListResponse:
    rows = (
        db.query(LlmProviderConfig)
        .order_by(LlmProviderConfig.priority.asc(), LlmProviderConfig.name.asc())
        .all()
    )
    return ProviderListResponse(providers=[_row_to_response(r) for r in rows])


@router.put("/{name}", response_model=ProviderResponse)
def upsert_provider(
    name: str = Path(..., pattern=r"^[a-z0-9_-]{1,50}$"),
    body: ProviderUpsertRequest = ...,
    _: object = Depends(require_admin()),
    db: Session = Depends(get_db),
) -> ProviderResponse:
    if name not in _KNOWN_PROVIDERS:
        raise HTTPException(
            status_code=400,
            detail=(f"Unknown provider {name!r}. Supported: {sorted(_KNOWN_PROVIDERS)}"),
        )

    row = db.query(LlmProviderConfig).filter(LlmProviderConfig.name == name).first()
    if row is None:
        if not body.api_key:
            raise HTTPException(status_code=400, detail="api_key required for first-time create")
        row = LlmProviderConfig(
            name=name,
            display_name=body.display_name,
            default_model=body.default_model,
            api_key_encrypted=body.api_key,
            base_url=body.base_url,
            is_enabled=body.is_enabled,
            priority=body.priority,
            extra_config=body.extra_config,
        )
        db.add(row)
    else:
        row.display_name = body.display_name
        row.default_model = body.default_model
        if body.api_key:
            row.api_key_encrypted = body.api_key
        row.base_url = body.base_url
        row.is_enabled = body.is_enabled
        row.priority = body.priority
        row.extra_config = body.extra_config

    db.commit()
    db.refresh(row)
    llm_factory.invalidate_cache()
    record_admin_action(
        db,
        actor=_,
        action="upsert",
        resource_type="llm_provider",
        resource_id=name,
    )
    return _row_to_response(row)


@router.delete("/{name}")
def delete_provider(
    name: str,
    _: object = Depends(require_admin()),
    db: Session = Depends(get_db),
) -> dict:
    row = db.query(LlmProviderConfig).filter(LlmProviderConfig.name == name).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Provider not configured")
    db.delete(row)
    db.commit()
    llm_factory.invalidate_cache()
    record_admin_action(
        db,
        actor=_,
        action="delete",
        resource_type="llm_provider",
        resource_id=name,
    )
    return {"deleted": name}


# ── Live model catalogue ───────────────────────────────────────────────────


@router.get("/{name}/models", response_model=ProviderModelsResponse)
async def list_upstream_models(
    name: str,
    _: object = Depends(require_admin()),
    db: Session = Depends(get_db),
) -> ProviderModelsResponse:
    """Proxy to the provider's own model-listing endpoint.

    Lets the admin pick `default_model` from the live upstream catalogue
    instead of typing it. Auth uses the API key already stored for the
    provider — no plaintext leaves the DB.
    """
    if name not in _KNOWN_PROVIDERS:
        raise HTTPException(status_code=400, detail=f"Unknown provider {name!r}")

    api_key = await db_in_thread(lambda: _resolve_api_key(db, name))
    try:
        if name == "anthropic":
            models = await _fetch_anthropic_models(api_key)
        elif name == "openai":
            models = await _fetch_openai_models(api_key)
        elif name == "gemini":
            models = await _fetch_gemini_models(api_key)
        else:  # pragma: no cover — guarded above
            raise HTTPException(status_code=400, detail="Unknown provider")
    except httpx.HTTPStatusError as e:
        logger.warning(
            "provider_models_fetch_failed name=%s status=%s", name, e.response.status_code
        )
        raise HTTPException(
            status_code=502,
            detail=f"Upstream {name} returned {e.response.status_code}",
        )
    except httpx.HTTPError as e:
        logger.warning("provider_models_fetch_error name=%s err=%s", name, e)
        raise HTTPException(status_code=504, detail=f"Upstream {name} unreachable")

    return ProviderModelsResponse(provider=name, models=models)


async def _fetch_anthropic_models(api_key: str) -> list[ModelOption]:
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            "https://api.anthropic.com/v1/models",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
        )
        resp.raise_for_status()
        data = resp.json()
    out: list[ModelOption] = []
    for item in data.get("data") or []:
        mid = item.get("id")
        if not mid:
            continue
        out.append(
            ModelOption(
                id=mid,
                display_name=item.get("display_name"),
                description=item.get("type"),
            )
        )
    return out


async def _fetch_openai_models(api_key: str) -> list[ModelOption]:
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            "https://api.openai.com/v1/models",
            headers={"Authorization": f"Bearer {api_key}"},
        )
        resp.raise_for_status()
        data = resp.json()
    out: list[ModelOption] = []
    for item in data.get("data") or []:
        mid = item.get("id")
        if not mid:
            continue
        # OpenAI returns embeddings, dall-e, etc — keep only chat-capable
        # `gpt-*`, `o1-*`, `o3-*`. Admin can still pick anything by typing.
        if not (mid.startswith("gpt-") or mid.startswith("o1") or mid.startswith("o3")):
            continue
        out.append(ModelOption(id=mid, display_name=mid))
    return out


async def _fetch_gemini_models(api_key: str) -> list[ModelOption]:
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            params={"key": api_key},
        )
        resp.raise_for_status()
        data = resp.json()
    out: list[ModelOption] = []
    for item in data.get("models") or []:
        full = item.get("name", "")
        # API returns "models/gemini-2.5-flash"; strip prefix
        mid = full.split("/", 1)[-1] if "/" in full else full
        if not mid:
            continue
        # Filter for models that support generateContent (chat-capable)
        methods = item.get("supportedGenerationMethods") or []
        if "generateContent" not in methods:
            continue
        out.append(
            ModelOption(
                id=mid,
                display_name=item.get("displayName") or mid,
                description=item.get("description"),
            )
        )
    return out
