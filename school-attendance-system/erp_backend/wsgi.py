"""WSGI / Gunicorn entrypoint for IndicPro ERP Backend.

Production Gunicorn usage (Linux):
    gunicorn -w 2 -k gthread --threads 4 -b 127.0.0.1:5001 wsgi:app
"""

from __future__ import annotations

from app import create_app

app = create_app()

