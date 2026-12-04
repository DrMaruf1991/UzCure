"""FROZEN for the migration chain (DD-9), copied from app/core/encryption.py on 2026-10-05.

Revisions load this file by path (alembic/versions/_frozen loader lines), never the live
application module, so a later change to app/core/encryption.py cannot change what an applied revision
did. Never edit: tests/migrations/test_no_new_migration_imports_live_app_code.py pins its
SHA-256. A revision that needs different SQL freezes a new file.
"""
import base64
import hashlib
import hmac
import logging
import os
import unicodedata
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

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
        env = os.environ.get("ENVIRONMENT", "production")
        # alembic/env.py imports app.core.config, whose load_dotenv puts a .env
        # BLIND_INDEX_KEY_V1 into os.environ before any revision runs.
        if env not in ("test", "testing", "development"):
            raise ValueError("BLIND_INDEX_KEY_V1 is required")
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


_encryptor: Optional[FieldEncryption] = None


def _ephemeral_key_allowed() -> bool:
    """Only the test harness may run on a generated key; nothing else, ever."""
    return os.environ.get("ENVIRONMENT", "production") == "test"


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
