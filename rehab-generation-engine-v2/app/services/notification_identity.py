"""W6-3: a notice never stores the patient's name; whoever renders it reads the name then.

80 template strings in notification_templates interpolate {patient_name}. Host emitters
pass the decrypted name in template_params, and the writers (NotificationService,
NotificationRouter) stored it in plaintext in notifications.template_params/title/body
and in the coalesce/digest queues, while the name itself is kept encrypted on `users`.

Decision W6-3 (ledger/decisions.md): store structurally, resolve at read time.
  * `structural()` is applied by every writer: the name is dropped from the parameters
    and the patient is kept by id (the row's patient_id, else the params' patient_id).
  * The stored English fallback is rendered with `stored_params()`: the generic
    four-language label (template `patient_name_fallback`), never a name.
  * A reader that shows the notice (host endpoints, through
    host-integration/w6-3-notice-readers.patch; the push render in
    NotificationService) passes `PatientNames(db).params(...)`, which puts the name
    back for that render only, decrypted from the patient's user row under the reader's
    own session (and so its RLS scope). A patient it cannot read renders as the label.
"""
from __future__ import annotations

from typing import Any, Mapping, Optional

NAME_PARAM = "patient_name"
FALLBACK_TEMPLATE = "patient_name_fallback"


def _patient_id(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def structural(
    params: Optional[Mapping[str, Any]], patient_id: Optional[int] = None
) -> tuple[dict, Optional[int]]:
    """The parameters a writer may store, and the patient they are about."""
    stored = dict(params or {})
    stored.pop(NAME_PARAM, None)
    return stored, patient_id if patient_id is not None else _patient_id(stored.get("patient_id"))


def fallback_label(lang: str) -> str:
    from app.services.notification_templates import render

    label, _ = render(FALLBACK_TEMPLATE, lang, {})
    return label


def stored_params(params: Optional[Mapping[str, Any]]) -> dict:
    """Parameters for the durable English fallback text: the generic label, never a name."""
    rendered = dict(params or {})
    rendered[NAME_PARAM] = fallback_label("en")
    return rendered


class PatientNames:
    """Resolve patient names for the renders of one reader (cached per patient)."""

    def __init__(self, db: Any) -> None:
        self.db = db
        self._names: dict[int, Optional[str]] = {}

    def name(self, patient_id: Optional[int]) -> Optional[str]:
        if patient_id is None:
            return None
        if patient_id not in self._names:
            self._names[patient_id] = self._lookup(patient_id)
        return self._names[patient_id]

    def _lookup(self, patient_id: int) -> Optional[str]:
        from app.models.patient import Patient
        from app.models.user import User

        try:
            row = (
                self.db.query(User.encrypted_full_name)
                .join(Patient, Patient.user_id == User.id)
                .filter(Patient.id == patient_id)
                .first()
            )
        except Exception:  # a reader never fails over a name
            return None
        name = row[0] if row else None
        return name.strip() if isinstance(name, str) and name.strip() else None

    def params(
        self,
        params: Optional[Mapping[str, Any]],
        patient_id: Optional[int],
        lang: str,
    ) -> dict:
        """Render-time parameters: the stored ones plus the patient's name (or the label)."""
        rendered = dict(params or {})
        pid = patient_id if patient_id is not None else _patient_id(rendered.get("patient_id"))
        rendered[NAME_PARAM] = self.name(pid) or fallback_label(lang)
        return rendered
