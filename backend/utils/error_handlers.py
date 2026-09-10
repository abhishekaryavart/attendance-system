from werkzeug.exceptions import HTTPException
from utils.response import error_response


def register_error_handlers(app):
    """
    Register centralized JSON error handlers on the Flask application instance.
    Ensures HTML error pages are never returned by the REST API.
    """

    @app.errorhandler(HTTPException)
    def handle_http_exception(e):
        """Handle standard HTTP exceptions with consistent JSON formatting."""
        app.logger.warning(f"HTTP Exception [{e.code}]: {e.description}")
        return error_response(
            message=e.description,
            status_code=e.code,
            error_type=e.name.replace(" ", "")
        )

    @app.errorhandler(Exception)
    def handle_generic_exception(e):
        """Handle unhandled exceptions to prevent stack traces from leaking."""
        app.logger.error(f"Unhandled Exception: {str(e)}", exc_info=True)
        return error_response(
            message="An unexpected internal server error occurred.",
            status_code=500,
            error_type="InternalServerError"
        )
