"""Admin-managed LLM provider configuration.

One row per LLM provider (anthropic, openai, gemini, …). The plan
generation factory reads `is_enabled=True` rows ordered by `priority`
and builds a primary → fallback chain at runtime. The API key is stored
Fernet-encrypted via the `EncryptedString` type decorator.
"""

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Integer,
    String,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func

from app.core.encryption import EncryptedString
from app.db.database import Base


class LlmProviderConfig(Base):
    __tablename__ = "llm_provider_configs"

    name = Column(String(50), primary_key=True)
    display_name = Column(String(100), nullable=False)
    api_key_encrypted = Column(EncryptedString(2048), nullable=True)
    default_model = Column(String(100), nullable=False)
    base_url = Column(String(255), nullable=True)
    is_enabled = Column(Boolean, nullable=False, default=True)
    priority = Column(Integer, nullable=False, default=100)
    extra_config = Column(JSONB, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
