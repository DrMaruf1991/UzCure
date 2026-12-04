"""Fresh, fail-closed authentication for every WebSocket event."""

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.security import decode_token, parse_positive_int_claim
from app.core.session_guard import session_auth_failure
from app.models.user import User


def get_token_clinic_id(payload: dict) -> int:
    """Return a positive clinic claim or reject an unbound tenant token."""
    raw_clinic_id = payload.get("current_clinic_id")
    if raw_clinic_id is None:
        raw_clinic_id = payload.get("active_clinic_id")
    if raw_clinic_id is None:
        raw_clinic_id = payload.get("clinic_id")
    try:
        clinic_id = parse_positive_int_claim(raw_clinic_id)
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing clinic context",
        )
    return clinic_id


def require_token_clinic(payload: dict, clinic_id: int) -> None:
    """Enforce the same immutable JWT clinic binding for every WebSocket."""
    if get_token_clinic_id(payload) != int(clinic_id):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token clinic context mismatch",
        )


def require_live_websocket_session(db: Session, token: str) -> tuple[dict, User]:
    """Revalidate token, account, and persisted session from fresh database state."""
    db.expire_all()
    payload = decode_token(token)
    try:
        user_id = parse_positive_int_claim(payload["sub"])
        sid = parse_positive_int_claim(payload["sid"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    user = db.query(User).filter(User.id == user_id).first()
    failure = session_auth_failure(db, user=user, sid=sid)
    if failure is not None:
        code = (
            status.HTTP_403_FORBIDDEN
            if failure == "account_deactivated"
            else status.HTTP_401_UNAUTHORIZED
        )
        raise HTTPException(status_code=code, detail=failure)

    if user.must_change_password:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="password_change_required"
        )

    return payload, user
