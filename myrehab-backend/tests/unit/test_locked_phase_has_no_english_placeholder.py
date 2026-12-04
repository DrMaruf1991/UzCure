from app.api.endpoints.plans import _patient_visible_phases


def test_locked_phase_without_title_has_no_placeholder_or_message():
    rehab = {"phases": [{"phase_number": 1, "title": "Start"}, {"phase_number": 2}]}
    out = _patient_visible_phases(rehab, 1)
    assert out[0]["title"] == "Start"
    assert out[1]["locked"] is True
    assert out[1]["title"] is None
    assert "message" not in out[1]


def test_locked_phase_keeps_its_title():
    rehab = {"phases": [{"phase_number": 1, "title": "Start"}, {"phase_number": 2, "title": "Build"}]}
    out = _patient_visible_phases(rehab, 1)
    assert out[1]["title"] == "Build"
    assert "message" not in out[1]
