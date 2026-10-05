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

    @app.errorhandler(ValueError)
    def handle_value_error(e):
        """Handle ValueError specifically for business logic exceptions like missing configs."""
        app.logger.warning(f"Value Error: {str(e)}")
        return error_response(
            message=str(e),
            status_code=400,
            error_type="BadRequest"
        )

    @app.errorhandler(Exception)
    def handle_generic_exception(e):
        """Handle unhandled exceptions to prevent stack traces from leaking."""
        if "CRITICAL ERROR: Unable to connect" in str(e) or "PostgreSQL database" in str(e):
            return error_response(
                message="The system database is currently offline or unreachable. Please try again later.",
                status_code=503,
                error_type="DatabaseUnavailable"
            )
        
        app.logger.error(f"Unhandled Exception: {str(e)}", exc_info=True)
        return error_response(
            message="An unexpected internal server error occurred.",
            status_code=500,
            error_type="InternalServerError"
        )
