
import pytest
from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.encryption import FieldEncryption


@pytest.fixture
def fernet_keys() -> tuple[str, str]:
    return Fernet.generate_key().decode(), Fernet.generate_key().decode()


def test_field_encryption_uses_v2_for_new_writes(
    monkeypatch: pytest.MonkeyPatch, fernet_keys: tuple[str, str]
) -> None:
    key_v1, key_v2 = fernet_keys
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("ENCRYPTION_KEY_V1", key_v1)
    monkeypatch.setenv("ENCRYPTION_KEY_V2", key_v2)

    encryptor = FieldEncryption()
    ciphertext = encryptor.encrypt("phi-value")

    # V2 must decrypt new ciphertext because it is the primary key.
    assert Fernet(key_v2.encode()).decrypt(ciphertext.encode()).decode() == "phi-value"

    # V1 should fail for newly encrypted values in rotation mode.
    with pytest.raises(InvalidToken):
        Fernet(key_v1.encode()).decrypt(ciphertext.encode())


def test_field_encryption_multifernet_decrypts_v1_data(
    monkeypatch: pytest.MonkeyPatch, fernet_keys: tuple[str, str]
) -> None:
    key_v1, key_v2 = fernet_keys
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("ENCRYPTION_KEY_V1", key_v1)
    monkeypatch.setenv("ENCRYPTION_KEY_V2", key_v2)

    old_ciphertext = Fernet(key_v1.encode()).encrypt(b"legacy-phi").decode()
    encryptor = FieldEncryption()

    assert encryptor.decrypt(old_ciphertext) == "legacy-phi"
    assert isinstance(encryptor.fernet, MultiFernet)


def test_field_encryption_works_in_single_key_mode(
    monkeypatch: pytest.MonkeyPatch, fernet_keys: tuple[str, str]
) -> None:
    key_v1, _ = fernet_keys
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("ENCRYPTION_KEY_V1", key_v1)
    monkeypatch.delenv("ENCRYPTION_KEY_V2", raising=False)

    encryptor = FieldEncryption()
    ciphertext = encryptor.encrypt("patient-name")

    assert encryptor.decrypt(ciphertext) == "patient-name"


def test_invalid_v2_in_test_env_falls_back_to_v1(
    monkeypatch: pytest.MonkeyPatch, fernet_keys: tuple[str, str]
) -> None:
    key_v1, _ = fernet_keys
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("ENCRYPTION_KEY_V1", key_v1)
    monkeypatch.setenv("ENCRYPTION_KEY_V2", "invalid-key")

    encryptor = FieldEncryption()
    ciphertext = encryptor.encrypt("safe-data")

    assert encryptor.decrypt(ciphertext) == "safe-data"

