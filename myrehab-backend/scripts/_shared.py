"""Shared utilities for development scripts."""
import os
import sys
from pathlib import Path

def setup_environment():
    """Setup path and validate environment."""
    SCRIPT_DIR = Path(__file__).resolve().parent
    BACKEND_DIR = SCRIPT_DIR.parent
    sys.path.insert(0, str(BACKEND_DIR))
    
    DATABASE_URL = os.environ.get("DATABASE_URL")
    if not DATABASE_URL:
        print("ERROR: DATABASE_URL not set")
        sys.exit(1)
    return DATABASE_URL

def get_engine():
    """Get database engine."""
    from sqlalchemy import create_engine
    return create_engine(setup_environment())
