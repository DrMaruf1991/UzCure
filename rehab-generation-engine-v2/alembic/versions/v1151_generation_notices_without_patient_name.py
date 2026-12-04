"""v1151: remove the plaintext patient name from stored generation notices (DC-2).

Until this build every completed generation wrote the patient's full name -- a
value kept encrypted on `users` -- in plaintext into `notifications.title`,
`notifications.body` and `notifications.template_params`, and into the
coalesce queue's `title`, `body` and `metadata_json`
(generation_notifications.queue_completion_notices). The notices are now
structural. This revision rewrites the rows already stored: `patient_name` is
dropped from the parameters and the stored English fallback is re-rendered from
the structural template. Read paths re-render from template_key + params, so
nothing a reader sees depends on the old text. Irreversible by design: the name
is not restored on downgrade.

Revision ID: v1151_generation_notices_without_patient_name
Revises: v1150_generation_records_follow_patient
"""

import json

from sqlalchemy import text

from alembic import op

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


revision = "v1151_generation_notices_without_patient_name"
down_revision = "v1150_generation_records_follow_patient"
branch_labels = None
depends_on = None

TEMPLATE_KEYS = ("plan_pending_ai_approval", "plan_requires_review")


def _params(value) -> dict:
    if isinstance(value, str):
        value = json.loads(value)
    return dict(value or {})


def upgrade() -> None:
    _frozen_module = _frozen("notification_render_20261005")
    render = _frozen_module.render

    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    # A system rewrite: under the strict policy an unset clinic sees nothing.
    bind.execute(text("SET LOCAL app.bypass_rls = 'on'"))
    rows = bind.execute(
        text(
            "SELECT id, template_key, template_params FROM notifications "
            "WHERE template_key = ANY(:keys)"
        ),
        {"keys": list(TEMPLATE_KEYS)},
    ).all()
    for row_id, key, raw in rows:
        params = _params(raw)
        params.pop("patient_name", None)
        title, body = render(key, "en", params)
        bind.execute(
            text(
                "UPDATE notifications SET title = :t, body = :b, "
                "template_params = CAST(:p AS jsonb) WHERE id = :id"
            ),
            {"t": title[:200], "b": body, "p": json.dumps(params), "id": row_id},
        )
    queued = bind.execute(
        text("SELECT id, metadata_json FROM notification_coalesce_queue WHERE metadata_json IS NOT NULL")
    ).all()
    for row_id, raw in queued:
        meta = _params(raw)
        key = meta.get("template_key")
        if key not in TEMPLATE_KEYS:
            continue
        params = _params(meta.get("template_params"))
        params.pop("patient_name", None)
        meta["template_params"] = params
        title, body = render(key, "en", params)
        bind.execute(
            text(
                "UPDATE notification_coalesce_queue SET title = :t, body = :b, "
                "metadata_json = CAST(:m AS json) WHERE id = :id"
            ),
            {"t": title[:200], "b": body, "m": json.dumps(meta), "id": row_id},
        )


def downgrade() -> None:
    # The removed name is not restored.
    pass
