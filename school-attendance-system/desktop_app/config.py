import os
import socket


def _local_backend_reachable(host: str = '127.0.0.1', port: int = 5000) -> bool:
    """Quick TCP check — does NOT make an HTTP request."""
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


class DesktopConfig:
    SECRET_KEY = os.getenv('DESKTOP_SECRET_KEY', 'desktop-admin-secret-key-4815162342')

    # Priority order:
    # 1. INDICPRO_API_URL env var (set by run_desktop.py after local backend starts)
    # 2. API_BASE_URL env var
    # 3. Auto-detect: if local backend is running use localhost, else use LAN IP
    @classmethod
    def _resolve_api_url(cls) -> str:
        explicit = os.getenv('INDICPRO_API_URL', '').strip() or os.getenv('API_BASE_URL', '').strip()
        if explicit:
            return explicit
        # Prefer local backend if reachable
        if _local_backend_reachable('127.0.0.1', 5000):
            return 'http://127.0.0.1:5000'
        # Fall back to LAN server
        return 'http://10.52.131.13:5000'

    API_BASE_URL  = os.getenv('INDICPRO_API_URL', '').strip() \
                    or os.getenv('API_BASE_URL', '').strip() \
                    or 'http://127.0.0.1:5000'

    APP_TITLE     = "IndicPro School Attendance — Desktop Portal"
    WINDOW_WIDTH  = 1280
    WINDOW_HEIGHT = 820
