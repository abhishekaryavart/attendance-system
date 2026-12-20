import os
import urllib.parse
from pathlib import Path
from dotenv import load_dotenv

# Load environment variables from .env file
env_path = Path(__file__).resolve().parent / '.env'
load_dotenv(dotenv_path=env_path)


class Config:
    """Base Configuration"""
    SECRET_KEY = os.getenv('SECRET_KEY', 'dev-secret-key-change-in-production-12345')
    DEBUG = os.getenv('DEBUG', 'True').lower() in ('true', '1', 't')
    TESTING = False
    CORS_ORIGINS = os.getenv('CORS_ORIGINS', '*')
    LOG_LEVEL = os.getenv('LOG_LEVEL', 'INFO')
    JSON_SORT_KEYS = False

    # Supabase / Database Settings
    SUPABASE_URL = os.getenv('SUPABASE_URL', '')
    SUPABASE_SERVICE_ROLE_KEY = os.getenv('SUPABASE_SERVICE_ROLE_KEY', '')
    DATABASE_URL = os.getenv('DATABASE_URL', '')

    @classmethod
    def validate(cls):
        """Validate configuration settings for current environment."""
        pass


class DevelopmentConfig(Config):
    """Development Configuration - Permissive defaults for dev environment."""
    DEBUG = True
    LOG_LEVEL = os.getenv('LOG_LEVEL', 'DEBUG')
    CORS_ORIGINS = os.getenv('CORS_ORIGINS', '*')


class TestingConfig(Config):
    """Testing Configuration"""
    TESTING = True
    DEBUG = True
    LOG_LEVEL = 'CRITICAL'
    SECRET_KEY = 'test-secret-key-for-unit-tests'
    CORS_ORIGINS = '*'
    SUPABASE_URL = ''
    SUPABASE_SERVICE_ROLE_KEY = ''



class ProductionConfig(Config):
    """Production Configuration - Enforces strict security rules."""
    DEBUG = False
    TESTING = False

    @classmethod
    def validate(cls):
        """Refuse execution if critical security settings or PostgreSQL DATABASE_URL are invalid in Production."""
        secret_key = os.getenv('SECRET_KEY', '').strip()
        lowered_secret = secret_key.lower()
        if (
            not secret_key
            or len(secret_key) < 16
            or 'change-in-production' in lowered_secret
            or 'dev-secret-key' in lowered_secret
            or 'test-secret-key' in lowered_secret
            or lowered_secret in {'changeme', 'secret', 'password'}
        ):
            raise ValueError(
                "CRITICAL SECURITY ERROR: SECRET_KEY environment variable must be explicitly set to a secure production secret key."
            )

        cors_origins = os.getenv('CORS_ORIGINS', '').strip()
        if not cors_origins or cors_origins == '*':
            raise ValueError(
                "CRITICAL SECURITY ERROR: CORS_ORIGINS must be set to explicit trusted domains (not wildcard '*') in Production mode."
            )

        database_url = os.getenv('DATABASE_URL', '').strip()
        parsed_db = urllib.parse.urlparse(database_url) if database_url else None
        if (
            not database_url
            or parsed_db is None
            or parsed_db.scheme not in ('postgresql', 'postgres')
            or not parsed_db.hostname
            or not parsed_db.path
            or parsed_db.path == '/'
        ):
            raise ValueError(
                "CRITICAL SECURITY ERROR: DATABASE_URL environment variable must be a valid PostgreSQL connection URL in Production mode."
            )

        cls.DEBUG = False
        cls.TESTING = False
        cls.SECRET_KEY = secret_key
        cls.CORS_ORIGINS = cors_origins
        cls.DATABASE_URL = database_url
        cls.SUPABASE_URL = os.getenv('SUPABASE_URL', '').strip()
        cls.SUPABASE_SERVICE_ROLE_KEY = os.getenv('SUPABASE_SERVICE_ROLE_KEY', '').strip()


config_by_name = {
    'development': DevelopmentConfig,
    'testing': TestingConfig,
    'production': ProductionConfig,
    'default': DevelopmentConfig
}


def get_config(env_name=None):
    """Retrieve configuration based on FLASK_ENV or provided environment name."""
    if env_name is None:
        env_name = os.getenv('FLASK_ENV', 'development').lower()

    config_cls = config_by_name.get(env_name, DevelopmentConfig)
    config_cls.validate()
    return config_cls
