"""v1184: stored notices no longer hold the patient's plaintext name (W6-3).

Host emitters passed the decrypted patient name in template_params, and the writers stored
it in plaintext in notifications.template_params/title/body and in the coalesce and digest
queues (metadata_json.template_params, title, body), while the name itself is kept encrypted
on `users`. The writers now store the patient by id only (app/services/notification_identity);
this revision rewrites the rows already stored: `patient_name` is dropped from the
parameters, the row keeps the patient by id (patient_id from the params when the column is
empty and that patient still exists), and the English fallback text is re-rendered from the template with the generic
label "Patient" -- exactly what the writers now store. Readers render the name from
patient_id at read time. v1151 did the same for the two generation notices.

Self-contained (DD-9): the render is the frozen copy in alembic/frozen. Irreversible by
design: the name is not restored on downgrade. A literal notice without a template (no
template_key) keeps its text with the stored name replaced by the label.

Revision ID: v1184_notices_without_patient_name
Revises: v1183_plan_job_queued_notify
"""

import json

from sqlalchemy import text

from alembic import op

revision = "v1184_notices_without_patient_name"
down_revision = "v1183_plan_job_queued_notify"
branch_labels = None
depends_on = None

# What app/services/notification_identity.stored_params puts in the durable English text.
_STORED_LABEL = "Patient"


def _frozen(name):
    """A helper frozen in alembic/frozen (DD-9): never the live application module."""
    import importlib.util
    import sys
    from pathlib import Path

    key = f"alembic_frozen_{name}"
    if key not in sys.modules:
        path = Path(__file__).resolve().parents[1] / "frozen" / f"{name}.py"
        spec = importlib.util.spec_from_file_location(key, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


def _dict(value) -> dict:
    if isinstance(value, str):
        value = json.loads(value)
    return dict(value or {})


def _patient_id(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _render(key, params, title, body, name):
    if not key:
        # A literal notice: its text was written with the name the params held.
        if isinstance(name, str) and name.strip():
            title = (title or "").replace(name, _STORED_LABEL)
            body = (body or "").replace(name, _STORED_LABEL)
        return title, body
    render = _frozen("notification_render_20261005").render
    rendered = dict(params)
    rendered["patient_name"] = _STORED_LABEL
    new_title, new_body = render(key, "en", rendered, fallback_title=title or "", fallback_body=body or "")
    return (new_title or "")[:200], new_body or ""


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    # A system rewrite: under the strict policy an unset clinic sees nothing.
    bind.execute(text("SET LOCAL app.bypass_rls = 'on'"))
    rows = bind.execute(text(
        "SELECT id, template_key, template_params, title, body, patient_id FROM notifications "
        "WHERE template_params ? 'patient_name'"
    )).all()
    for row_id, key, raw, title, body, patient_id in rows:
        params = _dict(raw)
        name = params.pop("patient_name", None)
        new_title, new_body = _render(key, params, title, body, name)
        bind.execute(
            text(
                "UPDATE notifications SET title = :t, body = :b, template_params = CAST(:p AS jsonb), "
                "patient_id = COALESCE(patient_id, (SELECT p.id FROM patients p WHERE p.id = :pid)) "
                "WHERE id = :id"
            ),
            {"t": new_title, "b": new_body, "p": json.dumps(params),
             "pid": _patient_id(params.get("patient_id")) if patient_id is None else patient_id,
             "id": row_id},
        )
    for table in ("notification_coalesce_queue", "notification_digest_queue"):
        queued = bind.execute(text(
            f"SELECT id, metadata_json, title, body FROM {table} WHERE metadata_json IS NOT NULL"
        )).all()
        for row_id, raw, title, body in queued:
            meta = _dict(raw)
            params = _dict(meta.get("template_params"))
            if "patient_name" not in params and "patient_name" not in meta:
                continue
            name = params.pop("patient_name", None) or meta.pop("patient_name", None)
            meta.pop("patient_name", None)
            meta["template_params"] = params
            new_title, new_body = _render(meta.get("template_key"), params, title, body, name)
            bind.execute(
                text(f"UPDATE {table} SET title = :t, body = :b, metadata_json = CAST(:m AS json) WHERE id = :id"),
                {"t": new_title, "b": new_body, "m": json.dumps(meta), "id": row_id},
            )


def downgrade() -> None:
    # The removed names are not restored.
    pass
