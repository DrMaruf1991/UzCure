from pathlib import Path

from app.schemas.responses import DoctorSafetyResultsMetricsResponse


ROOT = Path(__file__).resolve().parents[2]


def test_adherence_bands_are_unclassified_without_clinician_policy():
    metrics = DoctorSafetyResultsMetricsResponse(
        safe=0,
        restricted=0,
        blocked=0,
        pending=0,
        total=0,
        tracked_count=3,
        unclassified_adherence_count=3,
    )

    assert metrics.low_adherence_count is None
    assert metrics.mid_adherence_count is None
    assert metrics.high_adherence_count is None
    assert metrics.unclassified_adherence_count == metrics.tracked_count


def test_doctor_queues_do_not_restore_global_adherence_cutoffs():
    sources = [
        ROOT / "app/api/endpoints/doctor/dashboard.py",
        ROOT / "app/api/endpoints/doctor/safety.py",
    ]

    combined = "\n".join(path.read_text(encoding="utf-8") for path in sources)
    for invented_cutoff in ("completion_rate >= 70", "completion_rate < 40", "v < 40", "v >= 70"):
        assert invented_cutoff not in combined
