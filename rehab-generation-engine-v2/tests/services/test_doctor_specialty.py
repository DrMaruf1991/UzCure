import pytest

from app.services.doctor_specialty import canonicalize_specialty, validate_subspecialties


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("Cardiology", "cardiology"), ("neuroradiology", "radiology"), ("Physical Medicine", "rehabilitation")],
)
def test_canonical_parent(raw, expected):
    assert canonicalize_specialty(raw) == expected


@pytest.mark.parametrize("raw", ["", "general", "unspecified", "quantum medicine"])
def test_unsupported_specialty_fails_closed(raw):
    with pytest.raises(ValueError, match="unsupported_specialty"):
        canonicalize_specialty(raw)


def test_subspecialty_must_belong_to_parent():
    assert validate_subspecialties("radiology", ["neuroradiology", "Neuroradiology"]) == ["neuroradiology"]
    with pytest.raises(ValueError, match="unsupported_subspecialty"):
        validate_subspecialties("radiology", ["electrophysiology"])
