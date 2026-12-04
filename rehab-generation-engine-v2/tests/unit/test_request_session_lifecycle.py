"""Request-session lifetime regressions observed during overlapped App Service recycle."""

from sqlalchemy import create_engine

from app.db.database import SessionLocal
from app.models.user import User
from tests.fixture_schema import create_tables


def test_loaded_user_identity_survives_commit_and_request_teardown():
    """Auth dependencies return User after committing session last-seen state.

    The route must still be able to read the identity if request teardown closes
    the session before downstream response work completes during a recycle.
    """

    engine = create_engine("sqlite:///:memory:")
    create_tables(engine, User)
    db = SessionLocal(bind=engine)
    try:
        user = User(role="doctor", is_active=True, phone_verified=True)
        db.add(user)
        db.commit()
        user_id = user.id

        loaded = db.query(User).filter(User.id == user_id).one()
        assert loaded.role == "doctor"

        # Mirrors get_current_user(): it commits UserSession.last_seen_at after
        # loading User, then returns that ORM object to route dependencies.
        db.commit()
    finally:
        db.close()

    assert loaded.id == user_id
    assert loaded.role == "doctor"
    assert loaded.is_active is True
    engine.dispose()
