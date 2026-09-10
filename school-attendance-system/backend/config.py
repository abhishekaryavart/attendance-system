import os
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
        """Refuse execution if critical security values or Supabase secrets are missing in Production."""
        secret_key = os.getenv('SECRET_KEY', '').strip()
        if not secret_key or 'change-in-production' in secret_key.lower() or 'dev-secret-key' in secret_key.lower():
            raise ValueError("CRITICAL SECURITY ERROR: SECRET_KEY environment variable must be explicitly set to a secure production secret key.")

        cors_origins = os.getenv('CORS_ORIGINS', '').strip()
        if not cors_origins or cors_origins == '*':
            raise ValueError("CRITICAL SECURITY ERROR: CORS_ORIGINS must be set to explicit trusted domains (not wildcard '*') in Production mode.")

        supabase_url = os.getenv('SUPABASE_URL', '').strip()
        if not supabase_url or 'your-project-id' in supabase_url or not supabase_url.startswith('https://'):
            raise ValueError("CRITICAL SECURITY ERROR: SUPABASE_URL environment variable must be set to a valid Supabase project URL in Production mode.")

        supabase_key = os.getenv('SUPABASE_SERVICE_ROLE_KEY', '').strip()
        if not supabase_key or 'placeholder' in supabase_key.lower() or 'your-' in supabase_key.lower():
            raise ValueError("CRITICAL SECURITY ERROR: SUPABASE_SERVICE_ROLE_KEY environment variable must be explicitly set in Production mode.")

        cls.SECRET_KEY = secret_key
        cls.CORS_ORIGINS = cors_origins
        cls.SUPABASE_URL = supabase_url
        cls.SUPABASE_SERVICE_ROLE_KEY = supabase_key
        cls.DATABASE_URL = os.getenv('DATABASE_URL', '')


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
