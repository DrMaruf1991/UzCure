"""Legacy built-ins are retired by exact full-content identity, never row count."""
from copy import deepcopy
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.models.eb_notification import EBContent
from app.seeds import seed_eb_content as module
from tests.fixture_schema import create_tables

# Historical fixture, not clinical advice or a runtime source.
LEGACY = {'content_type': 'education_micro', 'condition_category': 'disc_herniation', 'title_en': 'Why Extension Matters', 'title_ru': 'Почему разгибание важно', 'title_uz': 'Nima uchun yozilish muhim', 'body_en': "In lumbar disc herniation, flexion increases intradiscal pressure by up to 40%. That's why your current plan emphasizes extension exercises.", 'body_ru': 'При грыже поясничного диска сгибание увеличивает внутридисковое давление до 40%. Поэтому ваш план делает упор на упражнения разгибания.', 'body_uz': "Bel disk churrasi paytida egilish disk ichidagi bosimni 40% gacha oshiradi. Shuning uchun sizning rejangiz yozilish mashqlariga e'tibor qaratadi.", 'evidence_source': 'Nachemson 1966, Wilke 1999', 'evidence_level': 'A'}


@pytest.mark.parametrize("change", [{"body_en":"Clinic edited body"}, {"title_ru":"Clinic title"},
    {"evidence_source":"New reviewed citation"}, {"version":2}, {"pmid":"999"}])
def test_retirement_preserves_modified_and_custom_rows(change):
    engine=create_engine("sqlite:///:memory:")
    create_tables(engine, EBContent)
    with Session(engine) as db:
        old=EBContent(**LEGACY)
        changed=EBContent(**{**deepcopy(LEGACY),**change})
        custom=EBContent(content_type="education_micro",condition_category="custom",title_en="Clinic content",body_en="Clinic text")
        db.add_all([old,changed,custom])
        db.commit()
        assert module.content_fingerprint(old) in module.RETIRED_BUILTIN_FINGERPRINTS
        result=module.seed_eb_content(db)
        assert result["inserted"] == 0 and result["deactivated"] == 1
        assert old.is_active is False and changed.is_active is True and custom.is_active is True
        assert db.query(EBContent).count() == 3
        assert module.seed_eb_content(db)["deactivated"] == 0
    engine.dispose()


def test_empty_database_never_receives_hardcoded_clinical_content():
    engine=create_engine("sqlite:///:memory:")
    create_tables(engine, EBContent)
    with Session(engine) as db:
        assert module.seed_eb_content(db)["inserted"] == 0
        assert db.query(EBContent).count() == 0
    assert len(module.RETIRED_BUILTIN_FINGERPRINTS) == 27
    engine.dispose()
