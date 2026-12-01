import logging


def get_logger(name: str) -> logging.Logger:
    """Return the module logger; uvicorn configures the handlers."""
    return logging.getLogger(name)
