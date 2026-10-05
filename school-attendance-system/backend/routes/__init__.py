from routes.health_routes import health_bp
from routes.auth_routes import auth_bp
from routes.admin_routes import admin_bp
from routes.qr_routes import qr_bp
from routes.attendance_routes import attendance_bp
from routes.report_routes import report_bp
from routes.school_routes import school_bp
from routes.notification_routes import notification_bp
from routes.audit_routes import audit_bp
from routes.teacher_routes import teacher_bp


def register_routes(app):
    """
    Registers all blueprint routes with the Flask app.
    """
    app.register_blueprint(health_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(qr_bp)
    app.register_blueprint(attendance_bp)
    app.register_blueprint(report_bp)
    app.register_blueprint(school_bp)
    app.register_blueprint(notification_bp)
    app.register_blueprint(audit_bp)
    app.register_blueprint(teacher_bp)
