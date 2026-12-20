import os
import logging
from flask import Flask
from flask_cors import CORS
from dotenv import load_dotenv

from config import get_config
from routes import register_routes
from utils.logger import setup_logger
from utils.error_handlers import register_error_handlers
from services.supabase_service import get_supabase_client

# Load environment variables
load_dotenv()


def create_app(config_object=None):
    """
    Application Factory for the School Teacher Attendance System Flask backend.
    """
    app = Flask(__name__)

    # Load Configuration
    if config_object is None:
        config_object = get_config()
    else:
        if isinstance(config_object, type) and hasattr(config_object, 'validate'):
            config_object.validate()

    app.config.from_object(config_object)

    # Setup Logging
    log_level = getattr(logging, app.config.get('LOG_LEVEL', 'INFO').upper(), logging.INFO)
    logger = setup_logger(app=app, log_level=log_level)
    logger.info("Initializing School Teacher Attendance System Backend API")

    # Setup CORS
    cors_origins = app.config.get('CORS_ORIGINS', '*')
    if cors_origins == '*':
        CORS(app, resources={r"/api/*": {"origins": "*"}})
    else:
        origins_list = [origin.strip() for origin in cors_origins.split(',') if origin.strip()]
        CORS(app, resources={r"/api/*": {"origins": origins_list}})
    logger.info(f"CORS enabled for origins: {cors_origins}")

    # Security Headers Middleware
    @app.after_request
    def set_security_headers(response):
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['X-XSS-Protection'] = '1; mode=block'
        response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
        return response

    # Register Error Handlers
    register_error_handlers(app)

    import uuid
    from flask import request, g

    @app.before_request
    def set_request_context():
        g.request_id = f"REQ-{uuid.uuid4().hex[:8].upper()}"
        
        # Secure IP resolution avoiding arbitrary spoofing.
        # Only trust proxy headers if explicitly configured to, otherwise fallback to remote_addr
        trust_proxy = app.config.get('TRUST_PROXY', False)
        if trust_proxy and request.headers.get('X-Forwarded-For'):
            g.client_ip = request.headers.get('X-Forwarded-For').split(',')[0].strip()
        else:
            g.client_ip = request.remote_addr or ""

    # Register Blueprint Routes
    register_routes(app)

    # Initialize PostgreSQL / Database Client (supports PostgreSQL DATABASE_URL without Supabase credentials)
    with app.app_context():
        db_url = (app.config.get('DATABASE_URL') or '').strip()
        supabase_url = (app.config.get('SUPABASE_URL') or '').strip()
        is_production = not app.config.get('TESTING', False) and app.config.get('DEBUG', True) is False
        if db_url:
            logger.info("PostgreSQL DATABASE_URL configured. Initializing database connection pool...")
            db_client = get_supabase_client()
            if is_production and db_client is None:
                raise RuntimeError("CRITICAL STARTUP ERROR: PostgreSQL database is unavailable in Production mode.")
        elif supabase_url and 'your-project-id' not in supabase_url:
            logger.info("Legacy Supabase configuration detected. Initializing database client...")
            db_client = get_supabase_client()
            if is_production and db_client is None:
                raise RuntimeError("CRITICAL STARTUP ERROR: Database client is unavailable in Production mode.")
        elif is_production:
            raise RuntimeError("CRITICAL STARTUP ERROR: DATABASE_URL must be configured in Production mode.")
        else:
            logger.info("Database credentials not configured in environment; running in local dev mode.")

    return app


app = create_app()

if __name__ == '__main__':
    host = os.getenv('HOST', '0.0.0.0')
    port = int(os.getenv('PORT', 5000))
    debug = app.config.get('DEBUG', False)

    app.logger.info(f"Starting server on http://{host}:{port} (debug={debug})...")
    app.run(host=host, port=port, debug=debug)
