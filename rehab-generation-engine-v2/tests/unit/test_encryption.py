"""
Unit tests for PHI encryption module
"""
import pytest
from app.core.encryption import FieldEncryption, hash_field, get_encryptor
from cryptography.fernet import Fernet


class TestFieldEncryption:
    """Test FieldEncryption class"""
    
    def test_encrypt_decrypt_roundtrip(self):
        """Test basic encryption and decryption"""
        key = Fernet.generate_key().decode()
        enc = FieldEncryption(key)
        
        original = "John Doe"
        encrypted = enc.encrypt(original)
        decrypted = enc.decrypt(encrypted)
        
        assert encrypted != original, "Encrypted value should differ from original"
        assert decrypted == original, "Decrypted value should match original"
    
    def test_encrypt_produces_different_ciphertext(self):
        """Fernet should produce different ciphertext for same plaintext (random IV)"""
        key = Fernet.generate_key().decode()
        enc = FieldEncryption(key)
        
        plaintext = "Sensitive Data"
        encrypted1 = enc.encrypt(plaintext)
        encrypted2 = enc.encrypt(plaintext)
        
        assert encrypted1 != encrypted2, "Same plaintext should produce different ciphertext"
        assert enc.decrypt(encrypted1) == plaintext
        assert enc.decrypt(encrypted2) == plaintext
    
    def test_encrypt_empty_string(self):
        """Empty strings should return empty"""
        key = Fernet.generate_key().decode()
        enc = FieldEncryption(key)
        
        assert enc.encrypt("") == ""
        assert enc.decrypt("") == ""
    
    def test_encrypt_none_returns_none(self):
        """None values should pass through"""
        key = Fernet.generate_key().decode()
        enc = FieldEncryption(key)
        
        # encrypt/decrypt expect strings, but models may pass None
        # In practice, TypeDecorator handles None before calling encrypt
        # But let's ensure graceful handling
        assert enc.encrypt(None) == None
        assert enc.decrypt(None) == None
    
    def test_decrypt_with_wrong_key_fails(self):
        """Decrypting with wrong key should raise error"""
        key1 = Fernet.generate_key().decode()
        key2 = Fernet.generate_key().decode()
        
        enc1 = FieldEncryption(key1)
        enc2 = FieldEncryption(key2)
        
        encrypted = enc1.encrypt("Secret")
        
        with pytest.raises(Exception):  # InvalidToken
            enc2.decrypt(encrypted)
    
    def test_encryption_key_from_environment(self, monkeypatch):
        """Encryption should use ENCRYPTION_KEY_V1 from environment"""
        test_key = Fernet.generate_key().decode()
        monkeypatch.setenv("ENCRYPTION_KEY_V1", test_key)
        
        enc = FieldEncryption()  # No key argument
        
        original = "Test Data"
        encrypted = enc.encrypt(original)
        decrypted = enc.decrypt(encrypted)
        
        assert decrypted == original
    
    def test_missing_key_in_production_raises_error(self, monkeypatch):
        """Production mode without key should raise error"""
        monkeypatch.delenv("ENCRYPTION_KEY_V1", raising=False)
        monkeypatch.setenv("ENVIRONMENT", "production")
        monkeypatch.setenv("DEPLOYMENT_CLASS", "production")  # S1/ENV-1: the class decides
        
        with pytest.raises(ValueError, match="ENCRYPTION_KEY_V1"):
            FieldEncryption()
    
    def test_missing_key_in_test_mode_uses_default(self, monkeypatch):
        """Test mode without key should use default (with warning)"""
        monkeypatch.delenv("ENCRYPTION_KEY_V1", raising=False)
        monkeypatch.setenv("ENVIRONMENT", "test")
        
        # Should not raise, uses default key
        enc = FieldEncryption()
        
        original = "Test"
        encrypted = enc.encrypt(original)
        decrypted = enc.decrypt(encrypted)
        
        assert decrypted == original


class TestHashField:
    """Test hash_field helper"""
    
    def test_hash_field_produces_64_char_hex(self):
        """SHA256 hash should be 64 hex characters"""
        result = hash_field("+998901234567")
        
        assert len(result) == 64, "SHA256 hex digest should be 64 chars"
        assert all(c in '0123456789abcdef' for c in result), "Should be hex"
    
    def test_hash_field_deterministic(self):
        """Same input should always produce same hash"""
        phone = "+998901234567"
        hash1 = hash_field(phone)
        hash2 = hash_field(phone)
        
        assert hash1 == hash2, "Hash should be deterministic"
    
    def test_hash_field_different_inputs(self):
        """Different inputs should produce different hashes"""
        hash1 = hash_field("+998901234567")
        hash2 = hash_field("+998909876543")
        
        assert hash1 != hash2, "Different inputs = different hashes"
    
    def test_hash_field_empty_string(self):
        """Empty string should return empty"""
        assert hash_field("") == ""
        assert hash_field(None) == ""
    
    def test_hash_field_unicode(self):
        """Unicode characters should be supported"""
        result = hash_field("Алишер Навоий")
        assert len(result) == 64


class TestGetEncryptor:
    """Test global encryptor singleton"""
    
    def test_get_encryptor_returns_singleton(self, monkeypatch):
        """get_encryptor should return same instance"""
        test_key = Fernet.generate_key().decode()
        monkeypatch.setenv("ENCRYPTION_KEY_V1", test_key)
        
        enc1 = get_encryptor()
        enc2 = get_encryptor()
        
        assert enc1 is enc2, "Should return same instance"
    
    def test_get_encryptor_works(self, monkeypatch):
        """Global encryptor should work correctly"""
        test_key = Fernet.generate_key().decode()
        monkeypatch.setenv("ENCRYPTION_KEY_V1", test_key)
        
        enc = get_encryptor()
        
        original = "PHI Data"
        encrypted = enc.encrypt(original)
        decrypted = enc.decrypt(encrypted)
        
        assert decrypted == original
