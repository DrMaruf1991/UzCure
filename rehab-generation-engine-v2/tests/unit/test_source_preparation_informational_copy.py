"""The privacy notice explains missing input, without inventing a review gate."""
from copy import deepcopy

import pytest

from app.features.plan_generation.application.review_localization import localized_review_result, review_detail


@pytest.mark.parametrize("language,ending", [
    ("en", "Check the original case text and add any clinical information the plan lacks."),
    ("ru", "Проверьте исходный текст случая и добавьте недостающие клинические сведения."),
    ("uz", "Asl holat matnini tekshiring va rejada yetishmayotgan klinik maʼlumotlarni qoʻshing."),
    ("uz-cyrl", "Асл ҳолат матнини текширинг ва режада етишмаётган клиник маълумотларни қўшинг."),
])
def test_informational_source_notice_preserves_warning_without_retired_review_instruction(language, ending):
    detail = review_detail("SOURCE_PREPARATION_REDACTION", language)
    assert detail.endswith(ending)
    stored = {"output_language": language, "__meta": {"safety": {
        "source_preparation_notices": [{"code": "SOURCE_PREPARATION_REDACTION", "detail": "Original audit explanation", "source_id": "synthetic-source"}]
    }}}
    original = deepcopy(stored)
    public = localized_review_result(stored)
    notice = public["__meta"]["safety"]["source_preparation_notices"][0]
    assert notice["detail"] == detail
    assert notice["detail_language"] == language
    assert notice["source_id"] == "synthetic-source"
    assert stored == original
