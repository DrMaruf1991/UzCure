"""v1054: give doctor_clinical_cases the translated columns it never had.

The My Hub "Clinical cases" tab rendered identical ENGLISH to every doctor.
Verified live on www.uzcure.com: the same nine titles came back in en, ru and
uz, byte for byte —

    ECG Interpretation: Classic ST-Elevation Pattern
    ECG Findings in Hyperkalemia
    Chest X-ray: Unilateral Hilar Enlargement in a Young Adult

Not a rendering bug and not a missing i18n key: `doctor_clinical_cases` has
`title VARCHAR(200)` and `content JSON` and NOTHING ELSE. There was no Uzbek to
render. Its sibling `doctor_journal_feeds` carries title_uz/title_ru and
summary_html_uz/_ru for exactly this reason; the case table was simply never
given them.

    title    VARCHAR(200)  ->  + title_uz  VARCHAR(300)
                               + title_ru  VARCHAR(300)
    content  JSON          ->  + content_uz JSON
                               + content_ru JSON

`title_*` are 300 not 200: Cyrillic and Uzbek renderings of a clinical title run
longer than the English, and truncation in this codebase has silently corrupted
Uzbek text before.

ADDITIVE AND NULLABLE. Existing rows keep working — the API and the UI fall
back to the English column when a translation is absent, so a case generated
before this migration still renders. Nothing is rewritten, nothing is dropped,
and downgrade simply removes the four columns.

Revision ID: v1054_localise_clinical_cases
Revises: v1053_encrypt_nurse_visit_phi
"""

import sqlalchemy as sa
from alembic import op

revision = "v1054_localise_clinical_cases"
down_revision = "v1053_encrypt_nurse_visit_phi"
branch_labels = None
depends_on = None


_TABLE = "doctor_clinical_cases"
_NEW_COLUMNS = (
    ("title_uz", sa.String(length=300)),
    ("title_ru", sa.String(length=300)),
    ("content_uz", sa.JSON()),
    ("content_ru", sa.JSON()),
)


def _existing_columns(bind) -> set[str]:
    inspector = sa.inspect(bind)
    if _TABLE not in inspector.get_table_names():
        return set()
    return {c["name"] for c in inspector.get_columns(_TABLE)}


def upgrade() -> None:
    bind = op.get_bind()
    existing = _existing_columns(bind)
    if not existing:
        # Table absent (fresh SQLite test DB built from metadata) — nothing to do.
        return
    for name, type_ in _NEW_COLUMNS:
        if name not in existing:
            op.add_column(_TABLE, sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    existing = _existing_columns(bind)
    if not existing:
        return
    for name, _type in reversed(_NEW_COLUMNS):
        if name in existing:
            op.drop_column(_TABLE, name)
