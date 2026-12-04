"""
Integration tests for EncryptedString SQLAlchemy type
"""
import pytest
from sqlalchemy import Column, Integer, String, create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from cryptography.fernet import Fernet

from app.core.encryption import EncryptedString, hash_field
from sqlalchemy import text

# Test model (renamed to avoid pytest collection)
Base = declarative_base()


class EncryptedTestModel(Base):
    """Test model with encrypted fields"""
    __tablename__ = "test_encrypted"
    
    id = Column(Integer, primary_key=True)
    name = Column(EncryptedString(512))  # Encrypted
    name_hash = Column(String(64), index=True)  # Hash for search
    phone = Column(EncryptedString(512))  # Encrypted
    phone_hash = Column(String(64), index=True)  # Hash for search


@pytest.fixture
def test_db(monkeypatch):
    """Create in-memory SQLite database for testing"""
    # Set test encryption key
    test_key = Fernet.generate_key().decode()
    monkeypatch.setenv("ENCRYPTION_KEY_V1", test_key)
    monkeypatch.setenv("ENVIRONMENT", "test")
    
    # Create engine and session
    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(engine)
    
    Session = sessionmaker(bind=engine)
    session = Session()
    
    yield session, engine
    
    session.close()
    engine.dispose()


class TestEncryptedStringType:
    """Test EncryptedString SQLAlchemy TypeDecorator"""
    
    def test_insert_and_retrieve_encrypted_data(self, test_db):
        """Data should be encrypted in DB but decrypted in model"""
        session, engine = test_db
        
        # Insert data
        obj = EncryptedTestModel(
            name="John Doe",
            name_hash=hash_field("John Doe"),
            phone="+998901234567",
            phone_hash=hash_field("+998901234567")
        )
        session.add(obj)
        session.commit()
        
        # Retrieve via ORM - should be decrypted
        retrieved = session.query(EncryptedTestModel).filter_by(id=obj.id).first()
        assert retrieved.name == "John Doe"
        assert retrieved.phone == "+998901234567"
        
        # Check raw DB - should be encrypted
        with engine.connect() as conn:
            raw_result = conn.execute(
                text(f"SELECT name, phone FROM {EncryptedTestModel.__tablename__} WHERE id = :id"),
                {"id": obj.id}
            ).fetchone()
            
            assert raw_result[0] != "John Doe", "Name should be encrypted in DB"
            assert raw_result[1] != "+998901234567", "Phone should be encrypted in DB"
            assert raw_result[0].startswith("gAAAA"), "Fernet ciphertext starts with gAAAA"
    
    def test_update_encrypted_field(self, test_db):
        """Updating encrypted field should work transparently"""
        session, _ = test_db
        
        obj = EncryptedTestModel(name="Original Name")
        session.add(obj)
        session.commit()
        
        # Update
        obj.name = "Updated Name"
        obj.name_hash = hash_field("Updated Name")
        session.commit()
        
        # Retrieve
        session.expire_all()
        retrieved = session.query(EncryptedTestModel).filter_by(id=obj.id).first()
        assert retrieved.name == "Updated Name"
    
    def test_null_values_pass_through(self, test_db):
        """Null values should remain null"""
        session, _ = test_db
        
        obj = EncryptedTestModel(name=None, phone=None)
        session.add(obj)
        session.commit()
        
        retrieved = session.query(EncryptedTestModel).filter_by(id=obj.id).first()
        assert retrieved.name is None
        assert retrieved.phone is None
    
    def test_empty_string_pass_through(self, test_db):
        """Empty strings should remain empty"""
        session, _ = test_db
        
        obj = EncryptedTestModel(name="", phone="")
        session.add(obj)
        session.commit()
        
        retrieved = session.query(EncryptedTestModel).filter_by(id=obj.id).first()
        assert retrieved.name == ""
        assert retrieved.phone == ""
    
    def test_search_by_hash(self, test_db):
        """Search should work via hash comparison"""
        session, _ = test_db
        
        # Insert multiple records
        session.add(EncryptedTestModel(
            name="Alice",
            name_hash=hash_field("Alice"),
            phone="+998901111111",
            phone_hash=hash_field("+998901111111")
        ))
        session.add(EncryptedTestModel(
            name="Bob",
            name_hash=hash_field("Bob"),
            phone="+998902222222",
            phone_hash=hash_field("+998902222222")
        ))
        session.commit()
        
        # Search by phone hash
        search_phone = "+998901111111"
        search_hash = hash_field(search_phone)
        
        found = session.query(EncryptedTestModel).filter(
            EncryptedTestModel.phone_hash == search_hash
        ).first()
        
        assert found is not None
        assert found.phone == "+998901111111"
        assert found.name == "Alice"
    
    def test_unicode_characters(self, test_db):
        """Unicode characters should be encrypted/decrypted correctly"""
        session, _ = test_db
        
        unicode_name = "Алишер Навоий"
        obj = EncryptedTestModel(name=unicode_name)
        session.add(obj)
        session.commit()
        
        retrieved = session.query(EncryptedTestModel).filter_by(id=obj.id).first()
        assert retrieved.name == unicode_name
    
    def test_long_text_encryption(self, test_db):
        """Longer text should be encrypted correctly"""
        session, _ = test_db
        
        long_text = "A" * 200  # 200 character string
        obj = EncryptedTestModel(name=long_text)
        session.add(obj)
        session.commit()
        
        retrieved = session.query(EncryptedTestModel).filter_by(id=obj.id).first()
        assert retrieved.name == long_text
        assert len(retrieved.name) == 200
