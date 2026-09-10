import os
import logging
from flask import current_app
from supabase import create_client, Client

logger = logging.getLogger('school_attendance')

# Global cached Supabase client instance (Singleton pattern)
_supabase_client = None


def get_supabase_client():
    """
    Retrieves or initializes the cached Supabase client instance.
    Uses the service_role key to execute backend operations securely.
    """
    global _supabase_client

    if _supabase_client is not None:
        return _supabase_client

    if current_app and current_app.config.get('TESTING'):
        url = current_app.config.get('SUPABASE_URL', '')
        key = current_app.config.get('SUPABASE_SERVICE_ROLE_KEY', '')
    elif os.getenv('PYTEST_CURRENT_TEST') and not (current_app and current_app.config.get('SUPABASE_URL')):
        return None
    elif current_app:
        url = current_app.config.get('SUPABASE_URL', os.getenv('SUPABASE_URL', ''))
        key = current_app.config.get('SUPABASE_SERVICE_ROLE_KEY', os.getenv('SUPABASE_SERVICE_ROLE_KEY', ''))
    else:
        url = os.getenv('SUPABASE_URL', '')
        key = os.getenv('SUPABASE_SERVICE_ROLE_KEY', '')

    url = url or ''
    key = key or ''

    if not url or not key or 'placeholder' in key.lower() or 'your-' in url.lower():
        logger.warning("Supabase credentials missing or placeholder values detected.")
        return None

    try:
        _supabase_client = create_client(url, key)
        logger.info("Supabase client initialized successfully.")
        return _supabase_client
    except Exception as e:
        logger.error(f"Error initializing Supabase client: {str(e)}")
        return None



def reset_supabase_client():
    """Reset cached Supabase client instance (useful during unit tests)."""
    global _supabase_client
    _supabase_client = None


def test_database_connection():
    """
    Performs a safe, read-only operation to test Supabase database connectivity.

    Returns:
        tuple: (status_code, response_dict)

    Expected Statuses:
      - Successful connection: 200 OK -> {"status": "ok", "database": "connected"}
      - Missing configuration: 503 Service Unavailable -> {"status": "error", "database": "not_configured"}
      - Connection/Query failure: 503 Service Unavailable -> {"status": "error", "database": "unavailable"}
    """
    if current_app:
        url = current_app.config.get('SUPABASE_URL', os.getenv('SUPABASE_URL', ''))
        key = current_app.config.get('SUPABASE_SERVICE_ROLE_KEY', os.getenv('SUPABASE_SERVICE_ROLE_KEY', ''))
    else:
        url = os.getenv('SUPABASE_URL', '')
        key = os.getenv('SUPABASE_SERVICE_ROLE_KEY', '')

    url = url or ''
    key = key or ''

    # Check if credentials are placeholders or unconfigured
    if not url or not key or 'placeholder' in key.lower() or 'your-' in url.lower():
        return 503, {
            "status": "error",
            "database": "not_configured"
        }


    client = get_supabase_client()
    if client is None:
        return 503, {
            "status": "error",
            "database": "unavailable"
        }

    try:
        # Harmless read-only query on school_settings table (select only id, limit 1)
        response = client.table("school_settings").select("id").limit(1).execute()

        # Verify query response returned
        if hasattr(response, 'data') or hasattr(response, 'count'):
            return 200, {
                "status": "ok",
                "database": "connected"
            }
        else:
            logger.error("Database query returned unexpected response object format.")
            return 503, {
                "status": "error",
                "database": "unavailable"
            }
    except Exception as e:
        # Log error safely without exposing raw connection strings or secrets
        logger.error(f"Database connectivity test failed: {str(e)}")
        return 503, {
            "status": "error",
            "database": "unavailable"
        }
