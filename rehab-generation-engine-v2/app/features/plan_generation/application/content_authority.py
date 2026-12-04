"""Disclose final body removals separately from rejected supporting statements."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Literal

WithholdingScope = Literal["content", "statement"]
STATEMENT_MESSAGE_KEY = "finding.UNVERIFIED_STATEMENTS_WITHHELD"
STATEMENT_DETAIL = (
    "These supporting statements were not confirmed by verification and were omitted. "
    "Review them before approval."
)
CONTENT_DETAIL = "These claims were not supported by verification and were withheld from the plan."


def is_statement_withholding(finding: Mapping[str, Any]) -> bool:
    """Read only the closed server scope, or its serialized message identity."""
    code = str(finding.get("code") or finding.get("kind") or "").upper()
    return code == "UNVERIFIED_CLAIMS_WITHHELD" and (
        finding.get("withholding_scope") == "statement"
        or finding.get("message_key") == STATEMENT_MESSAGE_KEY
    )


def withholding_message_key(finding: Mapping[str, Any], code: str) -> str:
    return STATEMENT_MESSAGE_KEY if is_statement_withholding(finding) else f"finding.{code}"


def stored_statement_withholding_paths(result: Mapping[str, Any]) -> frozenset[str]:
    """Accept only the consistent final classification stored by the server."""
    meta = result.get("__meta")
    safety = meta.get("safety") if isinstance(meta, Mapping) else None
    if not isinstance(safety, Mapping):
        return frozenset()
    gates = safety.get("gates")
    final = [gate for gate in gates if isinstance(gate, Mapping)
             and gate.get("gate") == "content_authority"] if isinstance(gates, list) else []
    if len(final) != 1 or final[0].get("decision") != "applied":
        return frozenset()

    def paths(value: Any) -> set[str] | None:
        if not isinstance(value, list) or any(not isinstance(path, str) or not path for path in value):
            return None
        return set(value)

    statements = paths(safety.get("withheld_statement_paths"))
    withheld = paths(safety.get("withheld_paths"))
    content = paths(final[0].get("withheld_content_paths"))
    classified_statements = paths(final[0].get("withheld_statement_paths"))
    if (statements is None or withheld is None or content is None or classified_statements is None
            or statements != classified_statements or content & statements
            or withheld != content | statements):
        return frozenset()
    return frozenset(statements)


def reconcile_withholding_findings(
    findings: Sequence[dict[str, Any]], *, content_withheld: set[str], withheld_paths: Sequence[str],
) -> list[dict[str, Any]]:
    """Use the final clinical decision; this projection changes no refusal or ID."""
    actually_withheld = set(withheld_paths)
    reconciled = []
    for finding in findings:
        if finding.get("kind") != "unverified_claims_withheld":
            reconciled.append(finding)
            continue
        remaining = [path for path in finding.get("paths", []) if path in actually_withheld]
        scopes: tuple[tuple[WithholdingScope, list[str]], ...] = (
            ("content", [path for path in remaining if path in content_withheld]),
            ("statement", [path for path in remaining if path not in content_withheld]),
        )
        for scope, paths in scopes:
            if not paths:
                continue
            reconciled.append({
                **finding, "paths": paths, "withholding_scope": scope,
                "subjects": {path: value for path, value in finding.get("subjects", {}).items()
                             if path in paths},
                "detail": STATEMENT_DETAIL if scope == "statement" else CONTENT_DETAIL,
            })
    return reconciled
