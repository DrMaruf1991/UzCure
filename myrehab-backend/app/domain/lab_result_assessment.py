"""What one lab result says about itself, and nothing more.

The interpretation of a result is read from the result's OWN data:

* its value and its unit, and
* its reference range, which the ingestion contract (`LabResultCreate`)
  carries in that same unit (one `unit` field covers value and range).

The range decides NORMAL versus LOW/HIGH. It does not decide CRITICAL: a
critical claim needs a source-supplied critical limit or a lab-supplied
critical flag, and the ingestion contract carries neither, so this module
never makes one. No numeric limit for any test lives in the host; the table
that used to (`patient_labs.CRITICAL_THRESHOLDS`) compared values in any
unit against limits in one fixed unit and called normal SI results critical.

A result that cannot be assessed against its own range -- no range, an
inverted range, no usable unit, no finite value -- is UNASSESSED. It is
stored as unknown (`is_abnormal = None`), never as normal and never as
critical; a clinician reviews it before the patient sees it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

LOW = "LOW"
HIGH = "HIGH"


@dataclass(frozen=True)
class LabAssessment:
    """`is_abnormal` is True / False when assessed, None when UNASSESSED."""

    is_abnormal: Optional[bool]
    direction: Optional[str] = None

    @property
    def assessed(self) -> bool:
        return self.is_abnormal is not None


UNASSESSED = LabAssessment(is_abnormal=None)


def _finite(number) -> Optional[float]:
    if number is None:
        return None
    try:
        value = float(number)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def assess_lab_result(value, unit, reference_min, reference_max) -> LabAssessment:
    """Assess `value` against the result's own reference range, in the result's own unit."""
    if unit is None or not str(unit).strip():
        return UNASSESSED
    measured = _finite(value)
    if measured is None:
        return UNASSESSED
    low, high = _finite(reference_min), _finite(reference_max)
    if (reference_min is not None and low is None) or (reference_max is not None and high is None):
        return UNASSESSED
    if low is None and high is None:
        return UNASSESSED
    if low is not None and high is not None and low > high:
        return UNASSESSED
    if low is not None and measured < low:
        return LabAssessment(is_abnormal=True, direction=LOW)
    if high is not None and measured > high:
        return LabAssessment(is_abnormal=True, direction=HIGH)
    return LabAssessment(is_abnormal=False)
