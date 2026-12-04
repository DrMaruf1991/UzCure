"""
Prompt Admin API -- Version management + A/B testing.
"""

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.deps import require_admin
from app.services.prompt_versioning import get_prompt_registry, PromptVersion

from app.schemas.responses import (
    PromptListResponse,
    PromptVersionListResponse,
    PromptActionResponse,
    PromptCompareResponse,
)


router = APIRouter()


class PromptCreate(BaseModel):
    name: str
    version: str
    template: str
    description: str = ""
    activate: bool = False


@router.get("/prompts", response_model=PromptListResponse)
def list_all_prompts(current_user=Depends(require_admin())) -> dict:
    """List all prompt families and their active versions."""
    registry = get_prompt_registry().list_all()
    prompts = [{"name": name, **info} for name, info in registry.items()]
    return {"prompts": prompts}


@router.get("/prompts/{name}/versions", response_model=PromptVersionListResponse)
def list_prompt_versions(name: str, current_user=Depends(require_admin())) -> dict:
    """List all versions of a prompt."""
    versions = get_prompt_registry().list_versions(name)
    if not versions:
        raise HTTPException(404, f"Prompt '{name}' not found")
    return {"prompt": name, "versions": versions}


@router.post("/prompts/register", response_model=PromptActionResponse)
def register_prompt(req: PromptCreate, current_user=Depends(require_admin())) -> dict:
    """Register a new prompt version."""
    reg = get_prompt_registry()
    pv = PromptVersion(
        name=req.name,
        version=req.version,
        template=req.template,
        description=req.description,
        is_active=req.activate,
    )
    reg.register(pv)
    return {"registered": True, **pv.to_audit_dict()}


@router.post("/prompts/{name}/activate/{version}", response_model=PromptActionResponse)
def activate_prompt_version(
    name: str,
    version: str,
    current_user=Depends(require_admin()),
):
    """Activate a specific prompt version (rollback or promote)."""
    success = get_prompt_registry().set_active(name, version)
    if not success:
        raise HTTPException(404, f"Prompt {name} version {version} not found")
    return {"activated": True, "prompt": name, "version": version}


@router.get("/prompts/{name}/compare", response_model=PromptCompareResponse)
def compare_prompts(
    name: str,
    v1: str = Query(...),
    v2: str = Query(...),
    current_user=Depends(require_admin()),
):
    """Compare two prompt versions."""
    result = get_prompt_registry().compare(name, v1, v2)
    if not result:
        raise HTTPException(404, "One or both versions not found")
    return result
