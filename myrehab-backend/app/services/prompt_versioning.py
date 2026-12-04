"""
Prompt Versioning System
=========================
Every prompt gets a version + hash. Stored with every plan in audit.
Enables: A/B testing, safe rollback, performance tracking.

Usage:
    from app.services.prompt_versioning import get_active_prompt

    prompt = get_active_prompt("rehab_plan")
    rendered = prompt.render(case_history="...", exercises="...")
    # prompt.version = "v1.0"
    # prompt.hash = "a3f8c2..."
"""

import hashlib
import logging
from typing import Dict, List, Optional
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class PromptVersion:
    """A versioned prompt template."""

    name: str
    version: str
    template: str
    description: str = ""
    is_active: bool = True
    metadata: Dict = field(default_factory=dict)

    @property
    def hash(self) -> str:
        """SHA-256 of template content (first 16 chars)."""
        return hashlib.sha256(self.template.encode()).hexdigest()[:16]

    def render(self, **kwargs) -> str:
        """Render prompt with variables. Missing vars left as-is."""
        result = self.template
        for k, v in kwargs.items():
            result = result.replace("{" + k + "}", str(v))
        return result

    def to_audit_dict(self) -> dict:
        """Audit-friendly representation."""
        return {
            "prompt_name": self.name,
            "prompt_version": self.version,
            "prompt_hash": self.hash,
            "is_active": self.is_active,
        }


class PromptRegistry:
    """
    Registry of all prompt versions.
    Supports: active prompt selection, A/B testing, rollback.
    """

    def __init__(self):
        self._prompts: Dict[str, Dict[str, PromptVersion]] = {}
        self._active: Dict[str, str] = {}
        self._init_default_prompts()

    def _init_default_prompts(self):
        """Register default prompt templates."""
        self.register(
            PromptVersion(
                name="rehab_plan",
                version="v1.0",
                template="{system_instructions}\n\nPatient case:\n{case_history}\n\nAvailable exercises ({exercise_count} total):\n{exercise_list}\n\nGenerate rehabilitation plan in {language}.",
                description="Main plan generation prompt (v9.0 engine)",
                is_active=True,
            )
        )

        self.register(
            PromptVersion(
                name="feedback_analysis",
                version="v1.0",
                template="{system_instructions}\n\nAnalyze patient feedback:\n{feedback_text}\n\nCurrent plan summary:\n{plan_summary}",
                description="Patient feedback analysis",
                is_active=True,
            )
        )

        self.register(
            PromptVersion(
                name="exercise_discovery",
                version="v1.0",
                template="{system_instructions}\n\nGenerate evidence-based exercises for:\nCondition: {condition}\nSpecialty: {specialty}\nPhase: {phase}\n\nCite 5+ professional societies.",
                description="Tier-2 LLM exercise generation",
                is_active=True,
            )
        )

    def register(self, prompt: PromptVersion):
        """Register a new prompt version."""
        if prompt.name not in self._prompts:
            self._prompts[prompt.name] = {}
        self._prompts[prompt.name][prompt.version] = prompt
        if prompt.is_active:
            self._active[prompt.name] = prompt.version
        logger.info(
            f"[PromptRegistry] Registered {prompt.name} {prompt.version} (hash={prompt.hash})"
        )

    def get_active(self, name: str) -> Optional[PromptVersion]:
        """Get the active version of a prompt."""
        version = self._active.get(name)
        if not version:
            return None
        return self._prompts.get(name, {}).get(version)

    def get_version(self, name: str, version: str) -> Optional[PromptVersion]:
        return self._prompts.get(name, {}).get(version)

    def set_active(self, name: str, version: str) -> bool:
        """Activate a specific version (for rollback or promotion)."""
        if name in self._prompts and version in self._prompts[name]:
            old_ver = self._active.get(name)
            if old_ver and old_ver in self._prompts[name]:
                self._prompts[name][old_ver].is_active = False
            self._prompts[name][version].is_active = True
            self._active[name] = version
            logger.info(f"[PromptRegistry] Activated {name} {version}")
            return True
        return False

    def list_versions(self, name: str) -> List[Dict]:
        if name not in self._prompts:
            return []
        return [
            {
                "version": v.version,
                "hash": v.hash,
                "is_active": v.is_active,
                "description": v.description,
            }
            for v in self._prompts[name].values()
        ]

    def list_all(self) -> dict:
        return {
            name: {
                "active_version": self._active.get(name),
                "total_versions": len(versions),
                "versions": [v.version for v in versions.values()],
            }
            for name, versions in self._prompts.items()
        }

    def compare(self, name: str, v1: str, v2: str) -> Optional[Dict]:
        p1 = self.get_version(name, v1)
        p2 = self.get_version(name, v2)
        if not p1 or not p2:
            return None
        return {
            "prompt": name,
            "v1": {"version": v1, "hash": p1.hash, "length": len(p1.template)},
            "v2": {"version": v2, "hash": p2.hash, "length": len(p2.template)},
            "same_content": p1.hash == p2.hash,
            "length_diff": len(p2.template) - len(p1.template),
        }


# Singleton
_registry = None


def get_prompt_registry() -> PromptRegistry:
    global _registry
    if _registry is None:
        _registry = PromptRegistry()
    return _registry


def get_active_prompt(name: str) -> Optional[PromptVersion]:
    return get_prompt_registry().get_active(name)
