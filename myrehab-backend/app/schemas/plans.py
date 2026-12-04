from pydantic import BaseModel


class RehabPlanCreate(BaseModel):
    patient_id: int
    diagnosis: str
    plan_text: str
