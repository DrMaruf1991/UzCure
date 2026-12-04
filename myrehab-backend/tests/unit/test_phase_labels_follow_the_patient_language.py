from types import SimpleNamespace
from unittest.mock import Mock

from app.services.plan_slicer import PlanSlicer


def _phases(lang, locked_message=None):
    plan = SimpleNamespace(current_phase_number=2, total_phases=3)
    visibility = SimpleNamespace(
        can_see_phase=lambda n: n <= 2,
        locked_phase_message=locked_message,
        future_content_message="x",
    )
    slicer = PlanSlicer(Mock())
    slicer._get_active_plan_and_rules = Mock(return_value=(plan, visibility))
    return slicer.get_locked_future(1, lang)["phases"]


def test_ru_patient_gets_russian_phase_labels():
    done, active, locked = _phases("ru")
    assert done["label"] == "Этап 1 — завершён"
    assert active["label"] == "Этап 2 — в процессе"
    assert locked["label"] == "Этап 3 — закрыт"
    assert locked["message"] == "Откроется после того, как врач оценит ваш прогресс."


def test_uz_patient_gets_uzbek_phase_labels():
    done, active, locked = _phases("uz")
    assert done["label"] == "1-bosqich — yakunlangan"
    assert active["label"] == "2-bosqich — davom etmoqda"
    assert locked["label"] == "3-bosqich — yopiq"
    assert locked["message"] == "Shifokoringiz natijalaringizni koʻrib chiqqandan keyin ochiladi."
    assert _phases("uz-cyrl")[2]["label"] == "3-босқич — ёпиқ"


def test_doctor_authored_locked_message_is_kept():
    assert _phases("ru", "Ждите решения врача")[2]["message"] == "Ждите решения врача"


def test_unknown_language_falls_back_to_english():
    done, active, locked = _phases("fr")
    assert done["label"] == "Phase 1 — Completed"
    assert active["label"] == "Phase 2 — In progress"
    assert locked["label"] == "Phase 3 — Locked"
    assert locked["message"] == "Opens after your doctor reviews your progress."
