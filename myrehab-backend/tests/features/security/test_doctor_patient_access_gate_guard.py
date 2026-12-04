"""Doctor-patient access-gate guard — the "paused doctor can still act" class.

A doctor authorizes access to a specific patient by checking a ``DoctorPatient``
assignment. The canonical guard (`app/api/deps/patient_access.py::assert_patient_access`)
requires that assignment to be ACTIVE (`status == "active"`) in the resolved clinic.
But many endpoints historically hand-rolled the same check inline, and several
omitted `status == "active"` (and a couple omitted `clinic_id`): a doctor whose
assignment was paused/ended — or who belonged to a different clinic — could still
read or mutate the patient's data.

Those were fixed (routed through `assert_patient_access` or given the missing
predicate). This guard freezes the invariant so the class cannot silently return:
every INLINE access gate — a ``.filter(...)`` that pins all three of
``DoctorPatient.doctor_id`` + ``patient_id`` + ``clinic_id`` (the ownership+tenant
shape of a per-patient gate) — must ALSO pin ``status == "active"``.

Deliberately exempt: ``doctor_patient.py`` is the assignment-MANAGEMENT endpoint
(assign / unassign / check / reactivate). Its queries must see assignments of ANY
status by design (e.g. to reactivate a paused link instead of duplicating it), so
a status filter there would be wrong. Listings (``doctor_id`` + ``clinic_id``, no
``patient_id``) and ownership-resolution (``patient_id`` + ``clinic_id``, no
``doctor_id``) are not gates and are not matched by the three-key shape.

Pure-Python AST/text scan; runs in the fast job so a new inline gate that forgets
``status`` fails CI immediately.
"""

from __future__ import annotations

import pathlib
import re

import app.models  # noqa: F401 — anchor to locate the app package root

_API_ROOT = pathlib.Path(app.models.__file__).resolve().parents[1] / "api"

# Files exempt from the status requirement, each with the reason it legitimately
# queries DoctorPatient assignments of any status. Keep this list tiny and
# reviewed — it is the ONLY sanctioned way to gate a patient without status.
_EXEMPT_FILES: dict[str, str] = {
    "endpoints/doctor_patient.py": (
        "assignment-management endpoint: assign/unassign/check/reactivate must see "
        "assignments of any status (a status filter would break reactivation)."
    ),
}


def _filter_spans(src: str):
    """Yield (line_no, balanced-paren body) for every ``.filter(...)`` call."""
    for m in re.finditer(r"\.filter\(", src):
        i = m.end()
        depth = 1
        j = i
        while j < len(src) and depth:
            if src[j] == "(":
                depth += 1
            elif src[j] == ")":
                depth -= 1
            j += 1
        yield src[: m.start()].count("\n") + 1, src[i:j]


def _is_access_gate(body: str) -> bool:
    return (
        "DoctorPatient.doctor_id" in body
        and "DoctorPatient.patient_id" in body
        and "DoctorPatient.clinic_id" in body
    )


def _has_status_active(body: str) -> bool:
    return "DoctorPatient.status" in body and "active" in body


def test_every_inline_doctor_patient_gate_requires_status_active() -> None:
    """No inline doctor+patient+clinic gate may omit ``status == "active"``.

    If this fails, an endpoint gates access to a specific patient via a
    DoctorPatient assignment without requiring it to be ACTIVE — a paused/ended
    doctor could act. Fix: add ``DoctorPatient.status == "active"`` to the filter,
    or (preferably) route the check through
    ``app.api.deps.patient_access.assert_patient_access``.
    """
    offenders = []
    for path in sorted(_API_ROOT.rglob("*.py")):
        # as_posix() so the exemption keys (forward-slash) match on Windows too —
        # str(relative_to(...)) yields backslashes there, silently defeating the
        # _EXEMPT_FILES lookup and false-flagging the exempt assignment endpoint.
        rel = path.relative_to(_API_ROOT).as_posix()
        if rel in _EXEMPT_FILES:
            continue
        src = path.read_text(encoding="utf-8")
        for line_no, body in _filter_spans(src):
            if _is_access_gate(body) and not _has_status_active(body):
                offenders.append(f"api/{rel}:{line_no}")
    assert not offenders, (
        "Inline doctor-patient access gate(s) missing status=='active' (a paused/"
        "ended doctor could act on the patient):\n  " + "\n  ".join(offenders) + "\n"
        "Add DoctorPatient.status == 'active' to the filter, or route through "
        "assert_patient_access."
    )


def test_exempt_files_still_exist() -> None:
    """The exemptions must point at real files, so a rename can't hide a gap."""
    for rel in _EXEMPT_FILES:
        assert (_API_ROOT / rel).exists(), (
            f"Exempt file api/{rel} no longer exists — update _EXEMPT_FILES so the "
            "guard's allowlist stays honest."
        )


def test_guard_detects_a_gate_without_status() -> None:
    """Self-check: a gate body lacking status is flagged; one with it is not."""
    gate = (
        "DoctorPatient.doctor_id == d, DoctorPatient.patient_id == p, DoctorPatient.clinic_id == c,"
    )
    assert _is_access_gate(gate) and not _has_status_active(gate)
    assert _has_status_active(gate + ' DoctorPatient.status == "active",')
