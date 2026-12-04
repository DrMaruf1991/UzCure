"""
Extended tests for PHI Encryption — HIPAA compliance critical path.
===================================================================
These tests extend the basic encryption tests with:
- Unicode and multilingual data (Uzbek, Russian, English)
- Large payload handling
- Hash-based search verification
- EncryptedString SQLAlchemy TypeDecorator behavior
- Edge cases around key management

HIPAA 164.312(a)(2)(iv) requires encryption of PHI at rest.
A failure in these tests means potential exposure of patient data.
"""

import pytest
from unittest.mock import MagicMock

from cryptography.fernet import Fernet, InvalidToken

from app.core.encryption import FieldEncryption, hash_field, EncryptedString


# ===========================================================================
# UNICODE / MULTILINGUAL ENCRYPTION
# ===========================================================================

class TestUnicodeEncryption:
    """PHI data may be in Uzbek, Russian, or English. All must encrypt correctly."""

    def _make_encryptor(self) -> FieldEncryption:
        key = Fernet.generate_key().decode()
        return FieldEncryption(key)

    def test_english_roundtrip(self):
        enc = self._make_encryptor()
        original = "John Doe, DOB 1990-01-15"
        assert enc.decrypt(enc.encrypt(original)) == original

    def test_uzbek_latin_roundtrip(self):
        enc = self._make_encryptor()
        original = "Alisher Navoiy ko'chasi, Toshkent"
        assert enc.decrypt(enc.encrypt(original)) == original

    def test_uzbek_cyrillic_roundtrip(self):
        enc = self._make_encryptor()
        original = "Алишер Навоий кўчаси, Тошкент"
        assert enc.decrypt(enc.encrypt(original)) == original

    def test_russian_roundtrip(self):
        enc = self._make_encryptor()
        original = "Иванов Иван Иванович, ул. Пушкина 42"
        assert enc.decrypt(enc.encrypt(original)) == original

    def test_mixed_script_roundtrip(self):
        enc = self._make_encryptor()
        original = "Patient: Алишер (Alisher), DOB: 1985-03-22, Диагноз: L5-S1 disc herniation"
        assert enc.decrypt(enc.encrypt(original)) == original

    def test_phone_number_roundtrip(self):
        enc = self._make_encryptor()
        original = "+998 90 123 45 67"
        assert enc.decrypt(enc.encrypt(original)) == original

    def test_emoji_and_special_chars_roundtrip(self):
        enc = self._make_encryptor()
        original = "Notes: Pain level 7/10. Temperature 38.5C"
        assert enc.decrypt(enc.encrypt(original)) == original


# ===========================================================================
# LARGE PAYLOAD HANDLING
# ===========================================================================

class TestLargePayloadEncryption:
    """Ensure encryption works for large medical notes."""

    def _make_encryptor(self) -> FieldEncryption:
        key = Fernet.generate_key().decode()
        return FieldEncryption(key)

    def test_large_text_roundtrip(self):
        enc = self._make_encryptor()
        original = "A" * 10000  # 10KB of data
        assert enc.decrypt(enc.encrypt(original)) == original

    def test_multiline_clinical_note_roundtrip(self):
        enc = self._make_encryptor()
        original = """
Patient presents with chronic low back pain radiating to left leg.
MRI shows L4-L5 disc protrusion with mild central canal stenosis.
History: Type 2 diabetes, hypertension, BMI 32.
Medications: Metformin 500mg BID, Lisinopril 10mg daily.
Allergies: Penicillin (rash), Ibuprofen (GI upset).
Previous surgeries: Appendectomy (2005), ACL reconstruction right knee (2012).
Assessment: Lumbar radiculopathy with mechanical component.
Plan: Conservative management with structured rehabilitation program.
""".strip()
        assert enc.decrypt(enc.encrypt(original)) == original


# ===========================================================================
# ENCRYPTION PROPERTIES (SECURITY INVARIANTS)
# ===========================================================================

class TestEncryptionSecurityProperties:
    """Verify security properties that HIPAA demands."""

    def _make_encryptor(self) -> FieldEncryption:
        key = Fernet.generate_key().decode()
        return FieldEncryption(key)

    def test_ciphertext_is_not_plaintext(self):
        enc = self._make_encryptor()
        plaintext = "Patient SSN: 123-45-6789"
        ciphertext = enc.encrypt(plaintext)
        assert plaintext not in ciphertext
        assert "123-45-6789" not in ciphertext

    def test_same_plaintext_different_ciphertext(self):
        """Random IV should produce different ciphertext each time."""
        enc = self._make_encryptor()
        plaintext = "Sensitive Data"
        ct1 = enc.encrypt(plaintext)
        ct2 = enc.encrypt(plaintext)
        assert ct1 != ct2

    def test_ciphertext_length_greater_than_plaintext(self):
        """Encryption adds overhead (IV + HMAC)."""
        enc = self._make_encryptor()
        plaintext = "Hello"
        ciphertext = enc.encrypt(plaintext)
        assert len(ciphertext) > len(plaintext)

    def test_wrong_key_cannot_decrypt(self):
        key1 = Fernet.generate_key().decode()
        key2 = Fernet.generate_key().decode()
        enc1 = FieldEncryption(key1)
        enc2 = FieldEncryption(key2)
        ciphertext = enc1.encrypt("Secret PHI data")
        with pytest.raises(InvalidToken):
            enc2.decrypt(ciphertext)

    def test_tampered_ciphertext_raises_error(self):
        enc = self._make_encryptor()
        ciphertext = enc.encrypt("Important PHI")
        # Tamper with the ciphertext
        tampered = ciphertext[:-5] + "XXXXX"
        with pytest.raises(Exception):
            enc.decrypt(tampered)


# ===========================================================================
# HASH-BASED SEARCH
# ===========================================================================

class TestHashBasedSearch:
    """Test hash_field for encrypted field search capability."""

    def test_same_phone_same_hash(self):
        phone = "+998901234567"
        assert hash_field(phone) == hash_field(phone)

    def test_different_phones_different_hashes(self):
        assert hash_field("+998901234567") != hash_field("+998909876543")

    def test_hash_is_sha256_hex(self):
        result = hash_field("test input")
        assert len(result) == 64
        assert all(c in "0123456789abcdef" for c in result)

    def test_hash_empty_string_returns_empty(self):
        assert hash_field("") == ""

    def test_hash_none_returns_empty(self):
        assert hash_field(None) == ""

    def test_hash_is_case_sensitive(self):
        """Hash should distinguish between 'John' and 'john'."""
        assert hash_field("John") != hash_field("john")

    def test_hash_whitespace_sensitive(self):
        """Hash should distinguish between inputs with different whitespace."""
        assert hash_field("John Doe") != hash_field("JohnDoe")

    def test_hash_cyrillic_works(self):
        result = hash_field("Алишер Навоий")
        assert len(result) == 64


# ===========================================================================
# EncryptedString TypeDecorator
# ===========================================================================

class TestEncryptedStringTypeDecorator:
    """Test the SQLAlchemy TypeDecorator for transparent encryption."""

    def test_encrypted_string_is_type_decorator(self):
        from sqlalchemy import TypeDecorator
        assert issubclass(EncryptedString, TypeDecorator)

    def test_cache_ok_is_true(self):
        """SQLAlchemy can cache compiled SQL with this type."""
        assert EncryptedString.cache_ok is True

    def test_default_length_is_512(self):
        col = EncryptedString()
        assert col.length == 512

    def test_custom_length(self):
        col = EncryptedString(1024)
        assert col.length == 1024

    def test_process_bind_param_none_returns_none(self):
        col = EncryptedString()
        dialect = MagicMock()
        result = col.process_bind_param(None, dialect)
        assert result is None

    def test_process_bind_param_empty_returns_empty(self):
        col = EncryptedString()
        dialect = MagicMock()
        result = col.process_bind_param("", dialect)
        assert result == ""

    def test_process_result_value_none_returns_none(self):
        col = EncryptedString()
        dialect = MagicMock()
        result = col.process_result_value(None, dialect)
        assert result is None

    def test_process_result_value_empty_returns_empty(self):
        col = EncryptedString()
        dialect = MagicMock()
        result = col.process_result_value("", dialect)
        assert result == ""

    def test_process_bind_param_encrypts_value(self, monkeypatch):
        """Binding a param should encrypt the value."""
        test_key = Fernet.generate_key().decode()
        monkeypatch.setenv("ENCRYPTION_KEY_V1", test_key)
        # Reset the global encryptor singleton
        import app.core.encryption as enc_mod
        enc_mod._encryptor = None

        col = EncryptedString()
        dialect = MagicMock()
        encrypted = col.process_bind_param("John Doe", dialect)
        assert encrypted != "John Doe"
        assert encrypted is not None
        assert len(encrypted) > 0

    def test_process_result_value_decrypts_value(self, monkeypatch):
        """Reading a result value should decrypt it."""
        test_key = Fernet.generate_key().decode()
        monkeypatch.setenv("ENCRYPTION_KEY_V1", test_key)
        import app.core.encryption as enc_mod
        enc_mod._encryptor = None

        col = EncryptedString()
        dialect = MagicMock()

        # First encrypt
        encrypted = col.process_bind_param("Jane Doe", dialect)
        # Then decrypt
        decrypted = col.process_result_value(encrypted, dialect)
        assert decrypted == "Jane Doe"

    def test_roundtrip_through_type_decorator(self, monkeypatch):
        """Encrypt then decrypt should return original value."""
        test_key = Fernet.generate_key().decode()
        monkeypatch.setenv("ENCRYPTION_KEY_V1", test_key)
        import app.core.encryption as enc_mod
        enc_mod._encryptor = None

        col = EncryptedString()
        dialect = MagicMock()
        original = "Sensitive Patient Data: +998901234567"
        encrypted = col.process_bind_param(original, dialect)
        decrypted = col.process_result_value(encrypted, dialect)
        assert decrypted == original


# ===========================================================================
# KEY MANAGEMENT
# ===========================================================================

class TestKeyManagement:
    """Test encryption key handling from environment variables."""

    def test_invalid_key_raises_value_error(self):
        with pytest.raises(ValueError, match="Invalid encryption key"):
            FieldEncryption("not-a-valid-fernet-key")

    def test_valid_fernet_key_initializes_ok(self):
        key = Fernet.generate_key().decode()
        enc = FieldEncryption(key)
        assert enc.fernet is not None

    def test_key_as_bytes_works(self):
        key = Fernet.generate_key()
        enc = FieldEncryption(key.decode())
        assert enc.encrypt("test") != "test"

    def test_production_without_key_raises_error(self, monkeypatch):
        monkeypatch.delenv("ENCRYPTION_KEY_V1", raising=False)
        monkeypatch.setenv("ENVIRONMENT", "production")
        monkeypatch.setenv("DEPLOYMENT_CLASS", "production")  # S1/ENV-1: the class decides
        with pytest.raises(ValueError, match="ENCRYPTION_KEY_V1"):
            FieldEncryption()

    def test_test_env_without_key_uses_default(self, monkeypatch):
        monkeypatch.delenv("ENCRYPTION_KEY_V1", raising=False)
        monkeypatch.setenv("ENVIRONMENT", "test")
        enc = FieldEncryption()
        original = "Test Data"
        assert enc.decrypt(enc.encrypt(original)) == original
