import os

class DesktopConfig:
    SECRET_KEY = os.getenv('DESKTOP_SECRET_KEY', 'desktop-admin-secret-key-4815162342')
    API_BASE_URL = os.getenv('API_BASE_URL', 'http://127.0.0.1:5000')
    APP_TITLE = "School Teacher Attendance System — Admin Portal"
    WINDOW_WIDTH = 1280
    WINDOW_HEIGHT = 820
