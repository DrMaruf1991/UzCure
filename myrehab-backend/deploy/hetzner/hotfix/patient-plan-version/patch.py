"""Patient 360 hotfix for images built before main ffae0725.

rehab_plans.version_number is a Float and each new version adds 0.1, so a second
plan is 1.1, but PatientPlanItem declared it an int: GET /api/plans/patient/{id}
answered 500 for every patient with more than one plan. This makes the field
accept the float and keeps a whole version an integer on the wire, exactly as
main's ffae0725 does. It refuses to run on a file that does not look as expected.
"""

import sys
from pathlib import Path

path = Path(sys.argv[1])
src = path.read_text()

OLD_FIELD = "    version_number: Optional[int] = None\n"
CLASS = "class PatientPlanItem(BaseModel):\n"
if "_whole_versions_stay_integers" in src:
    print("already patched")
    sys.exit(0)
start = src.index(CLASS)
end = src.find("\nclass ", start + len(CLASS))
body = src[start:end]
if body.count(OLD_FIELD) != 1:
    sys.exit("PatientPlanItem.version_number is not the expected Optional[int] field")

NEW_FIELD = (
    "    # The column is a Float and each new version adds 0.1, so a second plan is\n"
    "    # 1.1. A whole version still leaves as an integer for clients that read one.\n"
    "    version_number: Optional[Union[int, float]] = None\n"
)
VALIDATOR = (
    "\n"
    "    @field_validator(\"version_number\", mode=\"before\")\n"
    "    @classmethod\n"
    "    def _whole_versions_stay_integers(cls, value: Any) -> Any:\n"
    "        if isinstance(value, float) and value.is_integer():\n"
    "            return int(value)\n"
    "        return value\n"
)
body = body.replace(OLD_FIELD, NEW_FIELD).rstrip("\n") + "\n" + VALIDATOR
src = src[:start] + body + src[end:]

# Imports the two names the field and the validator need.
lines = src.split("\n")
for i, line in enumerate(lines):
    if line.startswith("from pydantic import ") and "field_validator" not in line:
        lines[i] = line + ", field_validator"
    if line.startswith("from typing import ") and "Union" not in line:
        lines[i] = line + ", Union"
src = "\n".join(lines)
if "field_validator" not in src.split("class ")[0] or "Union" not in src.split("class ")[0]:
    sys.exit("could not add the imports")
path.write_text(src)
print("patched", path)
