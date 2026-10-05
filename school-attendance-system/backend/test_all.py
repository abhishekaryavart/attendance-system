import os
import sys
import pytest
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(__file__))
load_dotenv(os.path.join(os.path.dirname(__file__), '.env'))

if __name__ == '__main__':
    import app as _app_module
    _flask_app = _app_module.app
    _client = _flask_app.test_client()

    print("Checking if Supabase credentials exist and are active:")
    with _flask_app.app_context():
        from services.supabase_service import get_supabase_client
        client = get_supabase_client()
        if client:
            print("Supabase client initialized successfully (Real DB).")
        else:
            print("Supabase client is NONE! Falling back to Mock.")
