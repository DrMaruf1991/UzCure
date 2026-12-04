"""The author's wire schema must be at least as strict as the domain entity.

Staging job 3df322e9 (build 33a56ad, 2026-09-06): three layers ran and the
plan reached PROCEED, then `GeneratedPlan.model_validate` raised a pydantic
ValidationError in `to_generation_outcome` and the job ended UNEXPECTED_ERROR -
after the verification call had been paid for. The provider is bound by the
wire schema; the entity is what the server, the API and the doctor screen use.
Anything the entity forbids that the wire schema allows is a run that can fail
after the fact. This walks the plan tree and requires every entity constraint
to have an equal-or-stricter counterpart on the wire, so a new field cannot
reopen the gap; and it requires the pipeline's deterministic validation to
grade the authored body with the entity itself, so a residual mismatch is a
typed, named failure before layer 3 is called, never a crash after it.
"""

from __future__ import annotations

import datetime as _dt
import typing

import pytest
from annotated_types import Ge, Le, MaxLen, MinLen
from pydantic import BaseModel

from app.features.plan_generation.application.llm_functions import GROUNDED_REHAB_PLAN_SCHEMA
from app.features.plan_generation.domain import entities as E
from tests.pipeline_source import pipeline_source

PLAN_WIRE = GROUNDED_REHAB_PLAN_SCHEMA["properties"]["plan"]

# Fields the server sets after authoring and strips from the wire deliberately.
# The fields layer 2 never authors, read from the list the wire schema is built
# with, so the two cannot drift (a copy here fell behind when the workstation
# fields goals / doctor_notes / clinical_context were added, 2026-09-26).
from app.features.plan_generation.application.llm_functions import (  # noqa: E402
    _SERVER_OWNED_PLAN_FIELDS,
    SERVER_OWNED_PLAN_KEYS,
)

# Plus the delivered-shape keys the server sets right after authoring
# (`actions`, ledger HX B-09 / L-17).
SERVER_OWNED = frozenset(_SERVER_OWNED_PLAN_FIELDS) | frozenset(SERVER_OWNED_PLAN_KEYS)


def _unwrap(annotation):
    """The model class inside `X`, `X | None`, `list[X]`, `Optional[list[X]]`."""
    origin = typing.get_origin(annotation)
    if origin in (typing.Union, getattr(__import__("types"), "UnionType", typing.Union)):
        for arg in typing.get_args(annotation):
            if arg is not type(None):
                return _unwrap(arg)
    if origin is list:
        return _unwrap(typing.get_args(annotation)[0])
    return annotation


def _literal_values(annotation):
    origin = typing.get_origin(annotation)
    if origin is typing.Literal:
        return set(typing.get_args(annotation))
    if origin in (typing.Union, getattr(__import__("types"), "UnionType", typing.Union)):
        args = typing.get_args(annotation)
        for arg in args:
            if typing.get_origin(arg) is typing.Literal:
                # An Optional Literal admits null too (REG-2 instructions_basis): the strict
                # wire states it in its enum so the model can answer null for an authored exercise.
                return set(typing.get_args(arg)) | ({None} if type(None) in args else set())
    return None


def _walk(model: type[BaseModel], wire: dict, path: str, problems: list[str]) -> None:
    props = (wire or {}).get("properties") or {}
    for name, field in model.model_fields.items():
        if name in SERVER_OWNED:
            continue
        w = props.get(name)
        if w is None:
            problems.append(f"{path}.{name}: entity field has no wire counterpart")
            continue
        ann = field.annotation
        # numeric bounds and list lengths
        for meta in field.metadata or []:
            if isinstance(meta, Ge) and w.get("minimum", -float("inf")) < meta.ge:
                problems.append(f"{path}.{name}: entity ge={meta.ge}, wire minimum={w.get('minimum')}")
            if isinstance(meta, Le) and w.get("maximum", float("inf")) > meta.le:
                problems.append(f"{path}.{name}: entity le={meta.le}, wire maximum={w.get('maximum')}")
            if isinstance(meta, MinLen):
                key = "minItems" if w.get("type") == "array" else "minLength"
                if w.get(key, 0) < meta.min_length:
                    problems.append(f"{path}.{name}: entity min_length={meta.min_length}, wire {key}={w.get(key)}")
            if isinstance(meta, MaxLen):
                key = "maxItems" if w.get("type") == "array" else "maxLength"
                if w.get(key, float("inf")) > meta.max_length:
                    problems.append(f"{path}.{name}: entity max_length={meta.max_length}, wire {key}={w.get(key)}")
        # enumerations
        values = _literal_values(ann)
        if values is not None and not set(w.get("enum") or []) <= values:
            problems.append(f"{path}.{name}: entity Literal {sorted(map(str, values))}, wire enum={w.get('enum')}")
        inner = _unwrap(ann)
        if isinstance(inner, type) and issubclass(inner, BaseModel):
            child = w.get("items") if w.get("type") == "array" else w
            _walk(inner, child or {}, f"{path}.{name}", problems)
        elif inner in (_dt.date, _dt.datetime) and not (w.get("pattern") or w.get("format")):
            problems.append(f"{path}.{name}: entity {inner.__name__}, wire string without pattern/format")


def test_every_entity_constraint_has_a_wire_counterpart():
    problems: list[str] = []
    _walk(E.GeneratedPlan, PLAN_WIRE, "plan", problems)
    assert problems == [], "\n".join(problems)


def test_the_deterministic_validation_grades_the_body_with_the_entity():
    """A residual mismatch is named before layer 3 is paid for, not raised after it."""
    source = pipeline_source()
    assert "GeneratedPlan.model_validate" in source.split("async def run(")[1].split("# ── LAYER 3")[0], (
        "the authored body must be validated with the domain entity between layer 2 and layer 3"
    )
