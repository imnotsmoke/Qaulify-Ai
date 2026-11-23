"""
Application configuration loaded from environment variables.

All sensitive credentials and environment-specific settings are sourced
from environment variables via python-dotenv (loaded in run.py / wsgi.py).
"""

import os
from dotenv import load_dotenv

load_dotenv()


class Config:
    """Base configuration."""

    # Flask
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-key-change-in-production")
    FLASK_ENV = os.getenv("FLASK_ENV", "development")

    # Database — defaults to SQLite in development, PostgreSQL in production
    SQLALCHEMY_DATABASE_URI = os.getenv(
        "DATABASE_URL",
        "sqlite:///qualifyai.db",
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # OpenAI
    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")

    # Meta WhatsApp Cloud API
    WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN", "")
    WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
    WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "")

    # Calendly
    CALENDLY_API_KEY = os.getenv("CALENDLY_API_KEY", "")
    CALENDLY_WEBHOOK_SECRET = os.getenv("CALENDLY_WEBHOOK_SECRET", "")
    CALENDLY_LINK = os.getenv(
        "CALENDLY_LINK",
        "https://calendly.com/your-name/property-viewing",
    )
    CALENDLY_PAT = os.getenv("CALENDLY_PAT", "")

    # Scheduler (background follow-up jobs). Set to "false" on workers that
    # must not send automated messages (e.g. extra gunicorn workers).
    SCHEDULER_ENABLED = os.getenv("SCHEDULER_ENABLED", "true").lower() in (
        "1",
        "true",
        "yes",
    )

    # Agency info
    AGENCY_NAME = os.getenv("AGENCY_NAME", "QualifyAI Realty")
    AGENCY_LOGO_URL = os.getenv(
        "AGENCY_LOGO_URL",
        "https://via.placeholder.com/150",
    )


class DevelopmentConfig(Config):
    """Development configuration."""
    DEBUG = True


class ProductionConfig(Config):
    """Production configuration."""
    DEBUG = False


config_by_name = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
    "default": DevelopmentConfig,
}