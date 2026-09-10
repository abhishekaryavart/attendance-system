import logging
import sys


def setup_logger(app=None, log_level=logging.INFO):
    """
    Configures logging format and handlers for the application.
    """
    log_format = '%(asctime)s [%(levelname)s] [%(name)s]: %(message)s'
    date_format = '%Y-%m-%d %H:%M:%S'

    logging.basicConfig(
        level=log_level,
        format=log_format,
        datefmt=date_format,
        handlers=[
            logging.StreamHandler(sys.stdout)
        ]
    )

    logger = logging.getLogger('school_attendance')
    logger.setLevel(log_level)

    if app:
        app.logger.handlers = logger.handlers
        app.logger.setLevel(log_level)

    return logger
