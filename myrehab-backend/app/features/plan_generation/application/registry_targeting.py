"""Technical identity/availability observations; never clinical suitability."""
from __future__ import annotations

import re
from typing import Any


def registry_name_key(value: str) -> str:
    # Formatting separators may differ, but numeric qualifiers and meaningful
    # symbols cannot disappear. This key is used only in an owned-name lookup.
    if not isinstance(value, str):
        return ''
    return ' '.join(re.findall(r'[^\W_]+|[%*;]', value.casefold()))


def functional_target_observations(
    matches: list[list[tuple[str, str]]], offered_ids: set[str], *, include_names: bool = True
) -> dict[str, Any]:
    """Only retained registry identities enter metadata, never unknown input text.

    An ordinal joins the protected model transcript when investigation needs the
    original request. 'unmatched' refers to this active-index snapshot and exact
    identity lookup; it is not a catalogue-wide absence or clinical-fit claim.
    """
    targets = []
    for index, bucket in enumerate(matches):
        offered = [identifier for identifier, _ in bucket if identifier in offered_ids]
        targets.append({
            'input_index': index,
            'status': 'offered' if offered else ('limited' if bucket else 'unmatched'),
            'canonical_names': list(dict.fromkeys(name for _, name in bucket)) if include_names else [],
            'matching_candidate_count': len(bucket),
            'offered_ids': offered,
        })
    return {
        'state': 'observed',
        'scope': 'active_registry_exact_name_snapshot',
        'clinical_fit_assessed': False,
        'targets': targets,
    }
