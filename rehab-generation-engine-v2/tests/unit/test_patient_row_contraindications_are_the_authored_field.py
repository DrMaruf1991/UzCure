"""OM-71: the patient row's contraindications are the plan exercise's own verified field.

patient_projection.py said the field was "server-filled from the registry in resolve
(_surface_registry_safety)"; no such function exists, and the value is the authored,
verified leaf (withheld on a draft). A reader trusting the comment would present model
prose as registry content. The behaviour is pinned and the provenance statement must
name only code that exists.
"""

import ast
import re
from pathlib import Path

from app.features.plan_generation.application import patient_projection
from app.features.plan_generation.application.patient_projection import patient_exercise_row

ROOT = Path(__file__).resolve().parents[2]


def _row(exercise):
    return patient_exercise_row(exercise, phase_number=1, ex_index=0, exercise_id="X",
                                video_url=None, thumbnail_url=None, video_source=None)


def test_the_row_carries_the_exercise_field_and_nothing_else():
    assert _row({"name": "n", "contraindications": "authored text"})["contraindications"] == "authored text"
    assert _row({"name": "n"})["contraindications"] is None


def test_the_contraindications_provenance_names_only_code_that_exists():
    lines = Path(patient_projection.__file__).read_text(encoding="utf-8").splitlines()
    field = next(i for i, line in enumerate(lines) if line.strip().startswith('"contraindications":'))
    block = []
    for line in reversed(lines[:field]):
        if not line.strip().startswith("#"):
            break
        block.append(line)
    comment = " ".join(block)
    assert "server-filled from the registry" not in comment
    defined = set()
    for path in (ROOT / "app").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        defined |= {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    named = set(re.findall(r"\((_[a-z][a-z0-9_]{3,})\)", comment))
    assert named <= defined, sorted(named - defined)
