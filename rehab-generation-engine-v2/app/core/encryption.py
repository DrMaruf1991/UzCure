"""
PHI Encryption Module - HIPAA Compliance
=========================================
Field-level encryption for Protected Health Information (PHI) using Fernet.

HIPAA 164.312(a)(2)(iv) - Encryption and Decryption
This module provides transparent encryption/decryption for sensitive patient data.

Usage:
    # In models
    from app.core.encryption import EncryptedString

    class User(Base):
        encrypted_full_name = Column(EncryptedString(512))

    # Application code remains unchanged
    user.full_name = "John Doe"  # Encrypted before DB write
    print(user.full_name)         # Decrypted after DB read
"""

import json
import os
import base64
import hashlib
import hmac
import logging
import unicodedata
from typing import Optional, Any
from cryptography.fernet import Fernet, MultiFernet, InvalidToken
from sqlalchemy import TypeDecorator, String, LargeBinary, Text
from sqlalchemy.engine import Dialect

logger = logging.getLogger(__name__)


class FieldEncryption:
    """
    Fernet-based field encryption for PHI data.

    Features:
    - Symmetric encryption (same key for encrypt/decrypt)
    - Built-in message authentication (tamper detection)
    - Time-based expiration support (not used by default)

    Security:
    - Uses Fernet (AES-128-CBC + HMAC-SHA256)
    - Each encryption generates different ciphertext (random IV)
    - Key must be 32 url-safe base64-encoded bytes
    """

    def __init__(self, key: Optional[str] = None):
        """
        Initialize encryption with Fernet key(s), supporting MultiFernet key rotation.

        Key rotation mode: set both ENCRYPTION_KEY_V2 (new) and ENCRYPTION_KEY_V1 (old).
        - New data is encrypted with V2 (first key in MultiFernet).
        - Old data encrypted with V1 is still decryptable (V1 is the fallback).
        - Once all rows are re-encrypted, V1 can be removed.

        Args:
            key: Base64-encoded Fernet key (32 bytes). If None, reads ENCRYPTION_KEY_V1 from env.

        Raises:
            ValueError: If key is missing or invalid
        """
        # A GENERATED KEY EXISTS ONLY IN TESTS (DA-8, E5-2). It used to be issued
        # under ENVIRONMENT=development too, whenever the variable was missing,
        # invalid, or spelled in another letter case (a different name on Linux):
        # every row that process wrote was unreadable after a restart, and the
        # PHI migrations (v1004/v1058/v1060 call get_encryptor()) would have
        # re-encrypted existing PHI under a key that then no longer existed.
        # `ephemeral` says so on the instance; require_durable_encryption_key()
        # keeps every migration off such a key.
        self.ephemeral = False
        explicit_key = key is not None
        if key is None:
            key = os.environ.get("ENCRYPTION_KEY_V1", "")
        if not key:
            if _ephemeral_key_allowed():
                logger.warning("ENCRYPTION_KEY_V1 not set: ephemeral key for this test process")
                key = Fernet.generate_key().decode()
                self.ephemeral = True
            else:
                raise ValueError(
                    "ENCRYPTION_KEY_V1 environment variable is required for PHI encryption "
                    "(exact name, upper case). Generate with: python -c 'from "
                    "cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'"
                )

        try:
            fernet_v1 = Fernet(key.encode() if isinstance(key, str) else key)
        except Exception as e:
            if explicit_key:
                raise ValueError(f"Invalid encryption key: {e}")
            raise ValueError(f"Invalid ENCRYPTION_KEY_V1: {e}")

        # Key rotation: check for optional V2 key
        key_v2 = os.environ.get("ENCRYPTION_KEY_V2", "")
        if key_v2:
            try:
                fernet_v2 = Fernet(key_v2.encode() if isinstance(key_v2, str) else key_v2)
            except Exception as e:
                # Outside tests, ignoring it would write new rows under V1 while
                # the operator believes rotation is active.
                if not _ephemeral_key_allowed():
                    raise ValueError(f"Invalid ENCRYPTION_KEY_V2: {e}")
                logger.warning("Invalid ENCRYPTION_KEY_V2 in the test environment: V1 only")
                self.fernet = fernet_v1
                return
            # V2 is first — MultiFernet.encrypt() always uses the first key.
            # MultiFernet.decrypt() tries V2, then falls back to V1.
            self.fernet: Fernet | MultiFernet = MultiFernet([fernet_v2, fernet_v1])
            logger.info("Key rotation active (V2 primary, V1 fallback) — new writes use V2")
        else:
            self.fernet = fernet_v1
            logger.debug("Single key mode (V1) — set ENCRYPTION_KEY_V2 to enable key rotation")

    def encrypt(self, plaintext: str) -> str:
        """
        Encrypt plaintext string to base64-encoded ciphertext.

        Args:
            plaintext: String to encrypt

        Returns:
            Base64-encoded encrypted string

        Note:
            Same plaintext produces different ciphertext each time (random IV)
        """
        if not plaintext:
            return plaintext

        try:
            encrypted_bytes = self.fernet.encrypt(plaintext.encode("utf-8"))
            return encrypted_bytes.decode("utf-8")
        except Exception as e:
            logger.error(f"Encryption failed: {e}")
            raise

    def decrypt(self, ciphertext: str) -> str:
        """
        Decrypt base64-encoded ciphertext to plaintext.

        Args:
            ciphertext: Encrypted string from encrypt()

        Returns:
            Decrypted plaintext string

        Raises:
            InvalidToken: If ciphertext is corrupted or wrong key used
        """
        if not ciphertext:
            return ciphertext

        # Accept bytes / memoryview as well as str.
        #
        # EncryptedString declares `impl = String`, so every column using it is
        # expected to be VARCHAR — and users.encrypted_phone /
        # users.encrypted_full_name are. But llm_provider_configs.api_key_encrypted
        # was created as BYTEA (sa.LargeBinary in v958), and psycopg2 returns BYTEA
        # as a memoryview. `memoryview.encode` does not exist, so reading any
        # non-null value from that column raised
        #     AttributeError: 'memoryview' object has no attribute 'encode'
        # and took the whole table down with it — a SELECT over
        # llm_provider_configs could not complete, which is the query the
        # plan-generation provider chain is built from.
        #
        # Found on 2026-07-22 when a provider key was first ever stored: until
        # then every row had a NULL key and this path had never executed. The
        # column type is corrected by migration v1036, but decrypt() stays
        # permissive so that a binary-backed column can never resurrect this.
        if isinstance(ciphertext, memoryview):
            ciphertext = ciphertext.tobytes()
        token = ciphertext if isinstance(ciphertext, bytes) else ciphertext.encode("utf-8")

        try:
            decrypted_bytes = self.fernet.decrypt(token)
            return decrypted_bytes.decode("utf-8")
        except InvalidToken:
            logger.error("Decryption failed: Invalid token or wrong key")
            raise
        except Exception as e:
            logger.error(f"Decryption failed: {e}")
            raise


def hash_field(value: str) -> str:
    """
    Generate SHA256 hash for search indexing of encrypted fields.

    Used to enable search on encrypted data via hash comparison.

    Args:
        value: Plaintext value to hash

    Returns:
        64-character hex SHA256 hash

    Example:
        >>> hash_field("+998901234567")
        'a3b4c5d6e7f8...'  # 64-char hex

        # In model
        encrypted_phone = Column(EncryptedString(512))
        phone_hash = Column(String(64), index=True)

        # On search
        search_hash = hash_field("+998901234567")
        users = db.query(User).filter(User.phone_hash == search_hash)
    """
    if not value:
        return ""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_blind_index_value(value: str) -> str:
    """Canonicalize human-entered text before creating a blind index."""
    folded = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(unicodedata.normalize("NFKC", folded).split())


def blind_index_field(value: str, *, context: str) -> str:
    """Return a versioned, domain-separated HMAC blind index for PHI.

    The index key is deliberately independent from Fernet encryption keys: a
    Fernet rotation must never make existing lookup indexes unreadable. The
    version prefix makes a future blind-index rotation explicit and migratable.
    """
    key = os.environ.get("BLIND_INDEX_KEY_V1", "")
    if not key:
        from app.core.deployment_class import real_deployment as _real_deployment

        try:
            # Resolve every Pydantic settings source, including `.env` and
            # explicit Settings construction, rather than bypassing the
            # startup-validated configuration contract with os.environ alone.
            from app.core.config import get_settings

            key = get_settings().BLIND_INDEX_KEY_V1
        except Exception:
            if _real_deployment():
                raise
            key = "sUsCoDPYM7DguGCD4YwuwdxuUH8kryZx2hknOY70XcY="
    try:
        raw_key = base64.b64decode(key.encode("ascii"), altchars=b"-_", validate=True)
    except (ValueError, UnicodeError) as exc:
        raise ValueError("BLIND_INDEX_KEY_V1 must be a url-safe base64 key") from exc
    if len(raw_key) != 32:
        raise ValueError("BLIND_INDEX_KEY_V1 must decode to exactly 32 bytes")
    normalized = normalize_blind_index_value(value)
    payload = f"{context}\0{normalized}".encode("utf-8")
    digest = hmac.new(raw_key, payload, hashlib.sha256).hexdigest()
    return f"v1:{digest}"


# Global encryption instance (lazy-loaded)
_encryptor: Optional[FieldEncryption] = None


def _ephemeral_key_allowed() -> bool:
    """Only the test harness may run on a generated key; nothing else, ever."""
    from app.core.deployment_class import deployment_class

    return deployment_class() == "test"


def require_durable_encryption_key() -> None:
    """Refuse to continue without an explicit, valid ENCRYPTION_KEY_V1.

    Called by alembic/env.py before any revision runs: a data migration that
    encrypts existing PHI must never do so under a generated key, whatever
    DEPLOYMENT_CLASS says.
    """
    key = os.environ.get("ENCRYPTION_KEY_V1", "")
    if not key:
        raise RuntimeError(
            "ENCRYPTION_KEY_V1 is not set (exact name, upper case); migrations that "
            "encrypt PHI cannot run without the durable key"
        )
    try:
        Fernet(key.encode())
    except Exception as e:
        raise RuntimeError(f"ENCRYPTION_KEY_V1 is not a valid Fernet key: {type(e).__name__}")


def get_encryptor() -> FieldEncryption:
    """
    Get or create global encryption instance.

    Returns:
        Shared FieldEncryption instance
    """
    global _encryptor
    if _encryptor is None:
        _encryptor = FieldEncryption()
    return _encryptor


def reset_encryptor() -> None:
    """Drop the cached instance so the next call rebuilds it from the current keys.

    The cache is keyed on nothing: once built, it holds whatever ENCRYPTION_KEY_V1
    was set when the first caller arrived, and no later change to that variable is
    noticed. Production never changes the key in-process, so this exists for the
    two places that do — the rotation tests, which monkeypatch the key, and any
    harness that swaps environments between cases.

    Without it, `monkeypatch.setenv("ENCRYPTION_KEY_V1", ...)` restores the
    variable at the end of the test and leaves this instance holding the
    throwaway key for the rest of the session. Every later test then encrypts
    with one key and decrypts with another, and the failure surfaces far away
    as `cryptography.fernet.InvalidToken` — which is exactly how it surfaced:
    in a migration test, in a different database, half an hour later.
    """
    global _encryptor
    _encryptor = None


# =============================================================================
# SQLALCHEMY TYPE DECORATOR
# =============================================================================


class EncryptedString(TypeDecorator):
    """
    SQLAlchemy TypeDecorator for transparent field encryption.

    Automatically encrypts data before writing to database and decrypts
    after reading from database. Application code remains unchanged.

    Usage:
        class Patient(Base):
            __tablename__ = "users"

            # Encrypted field - stores ciphertext, sized for ~255 chars plaintext
            encrypted_full_name = Column(EncryptedString(512))

            # Optional: Hash for search indexing
            full_name_hash = Column(String(64), index=True)

        # Application code (via wrapper property)
        user.full_name = "John Doe"  # Automatically encrypted
        print(user.full_name)         # Automatically decrypted

        # Search via hash
        found = db.query(User).filter(
            User.full_name_hash == hash_field("John Doe")
        ).first()

    Notes:
        - Encrypted data is longer than plaintext (~50% overhead)
        - Use String(512) for 255-char plaintext capacity
        - Null values pass through unchanged
        - cache_ok=True allows caching of compiled SQL
    """

    impl = String
    cache_ok = True  # Safe to cache compiled SQL

    def __init__(self, length: int = 512, *args, **kwargs):
        """
        Initialize EncryptedString column type.

        Args:
            length: Max database column length (should be ~2x plaintext for encryption overhead)
                   Default 512 allows ~255 chars of plaintext
        """
        super().__init__(length, *args, **kwargs)
        self.length = length

    def process_bind_param(self, value: Optional[str], dialect: Dialect) -> Optional[str]:
        """
        Encrypt value before writing to database.

        Called automatically by SQLAlchemy when saving to DB.

        Args:
            value: Plaintext value from model
            dialect: SQLAlchemy dialect (not used)

        Returns:
            Encrypted value for database storage
        """
        if value is None:
            return None

        if not isinstance(value, str):
            value = str(value)

        if not value:  # Empty string
            return value

        try:
            encryptor = get_encryptor()
            encrypted = encryptor.encrypt(value)

            # Safety check: encrypted data fits in column
            if len(encrypted) > self.length:
                logger.warning(
                    f"Encrypted value length ({len(encrypted)}) exceeds column length ({self.length}). "
                    f"Original plaintext length: {len(value)}. Consider increasing column size."
                )

            return encrypted
        except Exception as e:
            logger.error(f"Failed to encrypt field: {e}")
            raise

    def process_result_value(self, value: Optional[str], dialect: Dialect) -> Optional[str]:
        """
        Decrypt value after reading from database.

        Called automatically by SQLAlchemy when loading from DB.

        Args:
            value: Encrypted value from database
            dialect: SQLAlchemy dialect (not used)

        Returns:
            Decrypted plaintext value for application use
        """
        if value is None:
            return None

        if not value:  # Empty string
            return value

        try:
            encryptor = get_encryptor()
            return encryptor.decrypt(value)
        except InvalidToken:
            logger.error(
                "Failed to decrypt field: Invalid token. "
                "This may indicate data corruption or wrong encryption key."
            )
            raise
        except Exception as e:
            logger.error(f"Failed to decrypt field: {e}")
            raise


class EncryptedText(TypeDecorator):
    """Transparent Fernet field encryption backed by an unbounded ``TEXT`` column.

    Identical in behavior to :class:`EncryptedString` (encrypt on write, decrypt
    on read, same ``ENCRYPTION_KEY_V1`` / ``_V2`` keys) but maps to ``TEXT``
    instead of ``VARCHAR(n)``. Use this for free-text PHI whose ciphertext length
    is unbounded — clinical notes, consent text, supporting guidelines — where a
    fixed ``VARCHAR`` length cap could truncate or reject long ciphertext.

    Usage:
        class PatientConsentRecord(Base):
            consent_text_shown = Column(EncryptedText, nullable=False)

    Notes:
        - Null and empty-string values pass through unchanged.
        - Decryption failure re-raises ``InvalidToken`` (no plaintext fallback),
          matching :class:`EncryptedString`.
    """

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: Optional[str], dialect: Dialect) -> Optional[str]:
        """Encrypt value before writing to database."""
        if value is None:
            return None

        if not isinstance(value, str):
            value = str(value)

        if not value:  # Empty string
            return value

        try:
            return get_encryptor().encrypt(value)
        except Exception as e:
            logger.error(f"Failed to encrypt text field: {e}")
            raise

    def process_result_value(self, value: Optional[str], dialect: Dialect) -> Optional[str]:
        """Decrypt value after reading from database."""
        if value is None:
            return None

        if not value:  # Empty string
            return value

        try:
            return get_encryptor().decrypt(value)
        except InvalidToken:
            logger.error(
                "Failed to decrypt text field: Invalid token. "
                "This may indicate data corruption or wrong encryption key."
            )
            raise
        except Exception as e:
            logger.error(f"Failed to decrypt text field: {e}")
            raise


class EncryptedDate(TypeDecorator):
    """Transparent Fernet encryption for a calendar date (e.g. patient DOB).

    Stores the date as an encrypted ISO-8601 ``YYYY-MM-DD`` string in a VARCHAR
    column and returns a ``datetime.date`` on read — so downstream age math
    (``dob.year`` / ``date.today() - dob``) keeps working unchanged. A
    ``datetime`` written in is normalised to its date component (DOB has no time
    component). Null/empty pass through.

    Same key as the other Encrypted* types (``ENCRYPTION_KEY_V1`` / ``_V2``).
    Decryption failure re-raises ``InvalidToken`` (no plaintext fallback).
    """

    impl = String
    cache_ok = True

    def __init__(self, length: int = 255, *args, **kwargs):
        super().__init__(length, *args, **kwargs)
        self.length = length

    def process_bind_param(self, value: Any, dialect: Dialect) -> Optional[str]:
        if value is None:
            return None
        import datetime as _dt

        if isinstance(value, _dt.datetime):
            value = value.date()
        if isinstance(value, _dt.date):
            iso = value.isoformat()
        elif isinstance(value, str):
            if not value:
                return value
            # Accept an ISO date/datetime string; normalise to the date part.
            iso = value.strip()[:10]
        else:
            iso = str(value)[:10]

        try:
            return get_encryptor().encrypt(iso)
        except Exception as e:
            logger.error(f"Failed to encrypt date field: {e}")
            raise

    def process_result_value(self, value: Optional[str], dialect: Dialect):
        if value is None or value == "":
            return None
        import datetime as _dt

        try:
            plain = get_encryptor().decrypt(value)
        except InvalidToken:
            logger.error(
                "Failed to decrypt date field: Invalid token. "
                "This may indicate data corruption or wrong encryption key."
            )
            raise
        except Exception as e:
            logger.error(f"Failed to decrypt date field: {e}")
            raise
        return _dt.date.fromisoformat(plain[:10])


class EncryptedFloat(TypeDecorator):
    """Fernet-encrypted float, stored as text and returned as ``float``.

    Exists for GPS coordinates on `nurse_visits`: a patient's home latitude and
    longitude are direct identifiers and were stored in the clear. Follows
    `EncryptedDate`, which already round-trips a non-string type.

    Safe here because those coordinates are never compared numerically anywhere
    in the codebase — verified before the change. Do NOT use this for a column
    the database must order, range-scan or index on: ciphertext destroys all of
    that, silently.
    """

    impl = String
    cache_ok = True

    def __init__(self, length: int = 255, *args, **kwargs):
        super().__init__(length, *args, **kwargs)

    def process_bind_param(self, value: Any, dialect: Dialect) -> Optional[str]:
        if value is None or value == "":
            return None
        try:
            return get_encryptor().encrypt(repr(float(value)))
        except (TypeError, ValueError) as e:
            logger.error(f"EncryptedFloat: value is not a number: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to encrypt float field: {e}")
            raise

    def process_result_value(self, value: Optional[str], dialect: Dialect):
        if value is None or value == "":
            return None
        try:
            plain = get_encryptor().decrypt(value)
        except InvalidToken:
            logger.error(
                "Failed to decrypt float field: Invalid token. "
                "This may indicate data corruption or wrong encryption key."
            )
            raise
        except Exception as e:
            logger.error(f"Failed to decrypt float field: {e}")
            raise
        return float(plain)


class EncryptedJSON(TypeDecorator):
    """Transparent Fernet-encrypted JSON column.

    Stores ciphertext as ``LargeBinary``. Application code reads/writes plain
    ``dict`` / ``list`` values; serialization (json.dumps) and encryption happen
    in :meth:`process_bind_param`, decryption + json.loads in
    :meth:`process_result_value`. Same key as :class:`EncryptedString`
    (``ENCRYPTION_KEY_V1`` / ``_V2``).
    """

    impl = LargeBinary
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> Optional[bytes]:
        if value is None:
            return None
        try:
            plaintext = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError) as e:
            logger.error(f"EncryptedJSON: failed to json-encode value: {e}")
            raise
        encryptor = get_encryptor()
        ciphertext = encryptor.encrypt(plaintext)
        return ciphertext.encode("utf-8")

    def process_result_value(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return None
        if isinstance(value, (bytes, bytearray, memoryview)):
            ciphertext = bytes(value).decode("utf-8")
        else:
            ciphertext = str(value)
        if not ciphertext:
            return None
        encryptor = get_encryptor()
        plaintext = encryptor.decrypt(ciphertext)
        try:
            return json.loads(plaintext)
        except (TypeError, ValueError) as e:
            logger.error(f"EncryptedJSON: failed to json-decode plaintext: {e}")
            raise


def safe_text(obj: Any, attr: str, fallback: str) -> str:
    """Read a possibly-encrypted column without letting a decrypt failure 500.

    A row written under a key generation that has since rotated raises on
    attribute access. One unreadable name must not take down a whole screen —
    the other twenty rows on it are fine, and a patient looking at "who can see
    my data" is exactly the person who should not be shown an error page.

    Third copy of this guard (about_safety, patient_family, caregiver_scope),
    so it lives here, beside the TypeDecorators that raise.
    """
    try:
        value = getattr(obj, attr, None)
        if value:
            return str(value)
    except Exception:  # noqa: BLE001 - unreadable ciphertext is not fatal here
        logger.warning("safe_text: could not read %s", attr, exc_info=False)
    return fallback
