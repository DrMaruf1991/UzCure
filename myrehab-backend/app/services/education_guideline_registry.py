"""Compatibility boundary for patient-education evidence.

Diagnosis-to-guideline mappings were removed because they were application-authored
clinical content rather than retrieved, versioned evidence. Patient education must
remain withheld until the evidence pipeline supplies applicable sources.
"""

from typing import Iterable, Optional


def guidelines_for(
    diagnosis: str,
    icd_code: Optional[str] = None,
    comorbidities: Optional[Iterable[str]] = None,
) -> list[str]:
    """Return no sources until real evidence retrieval is connected."""
    del diagnosis, icd_code, comorbidities
    return []


def format_for_prompt(sources: Iterable[str]) -> str:
    """Format only evidence supplied by an external, validated caller."""
    return "\n".join(f"- {source}" for source in sources if str(source).strip())
