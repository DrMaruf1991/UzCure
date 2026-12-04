"""ASGI export for the separately deployed mobile API service."""

from app.bootstrap.mobile_app import create_mobile_app

app = create_mobile_app()
