"""Local development entrypoint for IndicPro ERP Backend (port 5001)."""

from __future__ import annotations

from app import create_app

app = create_app()

if __name__ == "__main__":
    cfg = app.extensions["erp_config"]
    app.run(
        host=cfg.ERP_HOST,
        port=cfg.ERP_PORT,
        debug=cfg.DEBUG,
    )

