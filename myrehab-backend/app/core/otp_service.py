import hmac
import logging

logger = logging.getLogger(__name__)
import os
from datetime import datetime, timezone, timedelta
import secrets
import string
import uuid
from app.core.secure_logging import mask_phone
from app.core.encryption import hash_field

# NO load_dotenv() here (RC-40).
#
# This module used to call a bare `load_dotenv()` at import time, which
# repopulated os.environ from an untracked, per-developer .env as a side effect
# of importing it. That silently defeated
# `patch.dict(os.environ, ..., clear=True)` in the config tests -- ten of them
# failed locally and passed in CI, where no .env exists.
#
# `app.core.config` is the single, controlled place the file is read (see the
# ENV_FILE note there), and it is imported transitively by app.core.encryption
# above and explicitly in OTPService.__init__. The `os.getenv("ENVIRONMENT")`
# reads below therefore still resolve, and if ENVIRONMENT were ever absent they
# default to "production" -- the conservative branch, which keeps OTP echo off.


class OTPService:
    """OTP service with DB-backed storage (survives restarts).

    Uses the existing otp_codes table via OTPCode model.
    Falls back to in-memory if DB is unavailable.
    """

    MAX_ATTEMPTS = 3
    OTP_TTL_MINUTES = 5

    def __init__(self):
        # Pull from typed Settings — boss directive: secrets exclusively from .env.
        from app.core.config import settings

        self.sms_enabled = bool(settings.SMS_ENABLED)

        # In-memory fallback (used only when DB unavailable)
        self._mem_store = {}

    def generate_otp(self) -> str:
        return "".join(secrets.choice(string.digits) for _ in range(6))

    def _hash_otp(self, code: str, phone: str) -> str:
        """HIGH-17: Hash OTP with phone as salt — prevents plaintext storage in DB."""
        import hashlib

        salted = f"{phone}:{code}".encode("utf-8")
        return hashlib.sha256(salted).hexdigest()

    @staticmethod
    def _as_utc(dt: datetime) -> datetime:
        """Normalize DB datetimes to timezone-aware UTC for safe comparisons."""
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    def clean_phone(self, phone: str) -> str:
        cleaned = (
            phone.replace("+", "")
            .replace(" ", "")
            .replace("-", "")
            .replace("(", "")
            .replace(")", "")
        )
        if not cleaned.startswith("998") and len(cleaned) == 9:
            cleaned = "998" + cleaned
        return cleaned

    def _get_db(self):
        """Get a fresh DB session. Caller must close."""
        try:
            from app.db.database import SessionLocal

            return SessionLocal()
        except Exception:
            return None

    def store_otp(self, phone: str, code: str):
        cleaned = self.clean_phone(phone)
        expires = datetime.now(timezone.utc) + timedelta(minutes=self.OTP_TTL_MINUTES)

        db = self._get_db()
        db_failed = False
        if db:
            try:
                from app.models.otp_code import OTPCode

                phone_hash = hash_field(cleaned)
                # Invalidate old codes for this phone
                db.query(OTPCode).filter(
                    OTPCode.phone_hash == phone_hash, OTPCode.used == False
                ).update({"used": True})
                # Store new code (hashed — HIGH-17)
                otp_record = OTPCode(
                    id=str(uuid.uuid4()),
                    phone_hash=phone_hash,
                    code=self._hash_otp(code, cleaned),
                    created_at=datetime.now(timezone.utc),
                    expires_at=expires,
                    used=False,
                )
                db.add(otp_record)
                db.commit()
                return
            except Exception as e:
                db_failed = True
                logger.warning(f"[OTP] DB store failed, using memory: {e}")
                try:
                    db.rollback()
                except Exception:
                    logger.debug("[OTP] Rollback guard: secondary rollback failed")
            finally:
                db.close()
        else:
            db_failed = True

        if db_failed and not self._allow_memory_fallback():
            raise RuntimeError("OTP storage unavailable")

        # Fallback to memory
        self._mem_store[cleaned] = {"code": code, "expires_at": expires, "attempts": 0}

    # Dev/testing OTP bypass: accept '000000' ONLY in a development/test
    # ENVIRONMENT *and* with OTP_DEV_BYPASS_ENABLED set explicitly.
    #
    # "ENVIRONMENT != production" was the whole gate before, and staging runs
    # ENVIRONMENT=development, so the universal code signed anyone in on the
    # live staging host. An environment name is not consent to a bypass; the
    # operator opts in per host, the same way OTP_ECHO_ENABLED works.
    DEV_BYPASS_OTP = "000000"

    @staticmethod
    def _allow_memory_fallback() -> bool:
        """Allow memory fallback only outside production."""
        from app.core.deployment_class import real_deployment

        return not real_deployment()

    @classmethod
    def _dev_bypass_allowed(cls) -> bool:
        """Both conditions, read at call time so a test or a host can flip either."""
        from app.core.deployment_class import real_deployment

        # S1: only a declared local/test process may honour the bypass flag.
        if real_deployment():
            return False
        from app.core.config import settings

        return bool(getattr(settings, "OTP_DEV_BYPASS_ENABLED", False))

    @staticmethod
    def _normalize_otp_input(otp: str) -> str:
        """Normalize OTP input from clients that may drop leading zeros."""
        raw = str(otp).strip()
        if raw.isdigit() and len(raw) < 6:
            return raw.zfill(6)
        return raw

    def verify_otp(self, phone: str, otp: str) -> tuple:
        cleaned = self.clean_phone(phone)
        normalized_otp = self._normalize_otp_input(otp)
        db_failed = False

        # DEV BYPASS: accept '000000' as the universal OTP only where
        # _dev_bypass_allowed says so (development/test host that opted in).
        # This enables local testing without real SMS delivery; everywhere
        # else the code is an ordinary wrong guess and counts as one.
        if normalized_otp == self.DEV_BYPASS_OTP and self._dev_bypass_allowed():
            from app.core.deployment_class import deployment_class

            logger.info(f"[OTP] Dev bypass accepted for {mask_phone(phone)} (class={deployment_class()})")
            return True, "OK (dev bypass)"

        db = self._get_db()
        if db:
            try:
                from app.models.otp_code import OTPCode

                record = (
                    db.query(OTPCode)
                    .filter(
                        OTPCode.phone_hash == hash_field(cleaned),
                        OTPCode.used == False,
                    )
                    .order_by(OTPCode.created_at.desc())
                    .first()
                )

                if not record:
                    return False, "OTP not found. Request a new one."

                # Brute-force lockout: once MAX_ATTEMPTS wrong tries are recorded,
                # invalidate the code so even the correct OTP no longer verifies
                # (mirrors the in-memory fallback below).
                if (record.attempts or 0) >= self.MAX_ATTEMPTS:
                    record.used = True
                    db.commit()
                    return False, "Too many attempts. Request a new OTP."

                expires_at_utc = self._as_utc(record.expires_at)
                if datetime.now(timezone.utc) > expires_at_utc:
                    record.used = True
                    db.commit()
                    return False, "OTP expired. Request a new one."

                # Backward compatibility: accept either hashed storage (current)
                # or legacy plaintext OTP rows during transition. Constant-time
                # cmp on each candidate to avoid timing oracle on the hash.
                otp_hash = self._hash_otp(normalized_otp, cleaned)
                stored = record.code or ""
                if not (
                    hmac.compare_digest(stored, otp_hash)
                    or hmac.compare_digest(stored, normalized_otp)
                ):
                    record.attempts = (record.attempts or 0) + 1
                    db.commit()
                    return False, "Invalid OTP"

                # Success — mark used
                record.used = True
                db.commit()
                return True, "OK"
            except Exception:
                db_failed = True
                logger.exception("[OTP] DB verify failed, trying memory")
            finally:
                db.close()
        else:
            db_failed = True

        if db_failed and not self._allow_memory_fallback():
            return False, "OTP verification temporarily unavailable. Please try again."

        # Fallback: in-memory
        stored = self._mem_store.get(cleaned)
        if not stored:
            return False, "OTP not found. Request a new one."
        if stored["attempts"] >= self.MAX_ATTEMPTS:
            del self._mem_store[cleaned]
            return False, "Too many attempts. Request a new OTP."
        if datetime.now(timezone.utc) > stored["expires_at"]:
            del self._mem_store[cleaned]
            return False, "OTP expired. Request a new one."
        if stored["code"] != normalized_otp:
            stored["attempts"] += 1
            return False, "Invalid OTP"
        del self._mem_store[cleaned]
        return True, "OK"

    async def send_otp(self, phone: str, method: str = "auto") -> dict:
        code = self.generate_otp()
        self.store_otp(phone, code)

        logger.info(f"[OTP] Phone: {mask_phone(phone)}, Method: {method}")
        logger.info("[OTP] SMS delivery handled by caller (Eskiz); falling back to test mode")
        return {"code": code, "method": "test", "sent": True}


otp_service = OTPService()
