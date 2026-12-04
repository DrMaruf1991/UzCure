"""Exercise the database's real locale type, including script-specific tags."""
import pytest
from sqlalchemy import text

COLUMNS = (
    ('guideline_packs','language'), ('diagnosis_local_aliases','language'),
    ('condition_system_map','language'), ('icd10_keyword_map','language'),
    ('patient_education_cards','original_language'), ('plan_delivery_confirmation','language_viewed'),
)

@pytest.mark.integration
@pytest.mark.parametrize('table,column', COLUMNS)
def test_locale_column_round_trips_all_supported_script_tags(table,column):
    from app.db.database import engine
    if engine.dialect.name != 'postgresql':
        pytest.skip('PostgreSQL enforces VARCHAR widths; SQLite cannot prove this contract')
    with engine.begin() as conn:
        # CTAS preserves the source column type and width without touching any
        # clinical row or requiring unrelated mandatory fields in each table.
        conn.execute(text(f'CREATE TEMP TABLE locale_width_probe ON COMMIT DROP AS SELECT "{column}" AS locale FROM "{table}" WITH NO DATA'))
        for language in ('en','ru','uz-Latn','uz-Cyrl','uz','uz-cyrl'):
            conn.execute(text('INSERT INTO locale_width_probe(locale) VALUES (:language)'),{'language':language})
        assert conn.execute(text('SELECT locale FROM locale_width_probe')).scalars().all() == ['en','ru','uz-Latn','uz-Cyrl','uz','uz-cyrl']
