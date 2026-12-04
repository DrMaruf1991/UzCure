from fastapi import HTTPException, status, Depends
from sqlalchemy.orm import Session, joinedload
from app.api.deps import get_current_user
from app.db.database import get_db
from app.models.user import User
from app.models.patient import Patient


def enforce_patient_profile_complete(db: Session, user_id: int):
    """
    Verify patient has completed their profile (name and phone).
    """
    patient = (
        db.query(Patient)
        .options(joinedload(Patient.user))
        .filter(Patient.user_id == user_id)
        .first()
    )
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Patient profile not found"
        )
    user = patient.user
    if not user or not user.full_name or not user.phone:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Patient profile incomplete"
        )
    return patient


def require_verified_phone():
    def _guard(current_user=Depends(get_current_user), db: Session = Depends(get_db)):
        user_id = current_user.id
        user = db.query(User).filter(User.id == int(user_id)).first()
        if not user:
            raise HTTPException(status_code=401, detail="User not found")
        if not user.phone_verified:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Phone number must be verified"
            )
        return current_user

    return _guard
