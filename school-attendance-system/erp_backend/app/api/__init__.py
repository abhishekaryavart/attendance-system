"""Modular API blueprint registration."""

from __future__ import annotations

from flask import Flask

from app.api.academics import academics_bp
from app.api.admissions import admissions_bp
from app.api.auth import auth_bp
from app.api.billing import billing_bp
from app.api.communication import communication_bp
from app.api.enrollments import enrollments_bp
from app.api.examinations import exams_bp
from app.api.guardians import guardians_bp
from app.api.health import health_bp
from app.api.mobile_devices import mobile_devices_bp
from app.api.payments import payments_bp
from app.api.platform_admin import platform_bp
from app.api.reports import reports_bp
from app.api.school_admin import school_bp
from app.api.student_attendance import student_attendance_bp
from app.api.students import files_bp, students_bp
from app.api.transport import transport_bp


def register_blueprints(app: Flask) -> None:
    app.register_blueprint(health_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(platform_bp)
    app.register_blueprint(school_bp)
    app.register_blueprint(academics_bp)
    app.register_blueprint(admissions_bp)
    app.register_blueprint(students_bp)
    app.register_blueprint(guardians_bp)
    app.register_blueprint(enrollments_bp)
    app.register_blueprint(files_bp)
    app.register_blueprint(billing_bp)
    app.register_blueprint(payments_bp)
    app.register_blueprint(exams_bp)
    app.register_blueprint(transport_bp)
    app.register_blueprint(student_attendance_bp)
    app.register_blueprint(mobile_devices_bp)
    app.register_blueprint(communication_bp)
    app.register_blueprint(reports_bp)
