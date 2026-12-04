"""Application logging: one stream handler on the `shm` logger."""

import logging

_HANDLER_NAME = "shm"
_FORMAT = "%(levelname)s %(name)s: %(message)s"


def configure_logging() -> None:
    """Attach one stream handler to the `shm` logger at INFO; repeated calls add no second one.

    uvicorn configures only its own loggers, so `shm.*` records would otherwise reach the
    unconfigured root logger and `logging.lastResort`, which drops everything below WARNING.
    """
    root = logging.getLogger("shm")
    root.setLevel(logging.INFO)
    if any(handler.get_name() == _HANDLER_NAME for handler in root.handlers):
        return
    handler = logging.StreamHandler()
    handler.set_name(_HANDLER_NAME)
    handler.setFormatter(logging.Formatter(_FORMAT))
    root.addHandler(handler)


def get_logger(name: str) -> logging.Logger:
    """Return the module logger; call `configure_logging` once at startup for its handler."""
    return logging.getLogger(name)
