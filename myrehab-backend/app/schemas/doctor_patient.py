from pydantic import BaseModel


class AssignDoctorRequest(BaseModel):
    patient_id: int
    role: str = "specialist"  # primary | gp | specialist
