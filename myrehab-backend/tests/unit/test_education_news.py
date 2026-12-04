from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import ProgrammingError


def test_get_doctor_journal_feed():
    from app.services.education_news_service import get_doctor_journal_feed

    mock_db = MagicMock()
    mock_query = mock_db.query.return_value.filter.return_value.order_by.return_value.limit.return_value
    mock_query.all.return_value = [{"id": 1, "title": "Test feed", "is_read": False}]

    res = get_doctor_journal_feed(mock_db, doctor_id=1, limit=5)

    assert len(res) == 1
    assert res[0]["title"] == "Test feed"


def test_get_doctor_journal_feed_propagates_db_error():
    from app.services.education_news_service import get_doctor_journal_feed

    mock_db = MagicMock()
    mock_db.query.side_effect = ProgrammingError("SELECT ...", {}, Exception("missing table"))

    with pytest.raises(ProgrammingError):
        get_doctor_journal_feed(mock_db, doctor_id=1, limit=5)


def test_get_patient_education_cards():
    from app.services.education_news_service import get_patient_education_cards

    mock_db = MagicMock()
    mock_query = mock_db.query.return_value.filter.return_value.order_by.return_value.limit.return_value
    mock_query.all.return_value = [{"id": 1, "title_en": "Card 1", "is_read": False}]

    res = get_patient_education_cards(mock_db, patient_id=1, limit=5)

    # A legacy card without a content-bound clinician review stays stored,
    # but cannot become a new patient delivery.
    assert res == []


def test_get_patient_education_cards_propagates_db_error():
    from app.services.education_news_service import get_patient_education_cards

    mock_db = MagicMock()
    mock_db.query.side_effect = ProgrammingError("SELECT ...", {}, Exception("missing table"))

    with pytest.raises(ProgrammingError):
        get_patient_education_cards(mock_db, patient_id=1, limit=5)

