import logging
from collections.abc import Iterator

import pytest

from shm.core.logs import configure_logging, get_logger


@pytest.fixture
def shm_logger() -> Iterator[logging.Logger]:
    logger = logging.getLogger("shm")
    handlers, level = list(logger.handlers), logger.level
    logger.handlers.clear()
    yield logger
    logger.handlers[:] = handlers
    logger.setLevel(level)


def test_configure_logging_is_idempotent(shm_logger: logging.Logger) -> None:
    configure_logging()
    configure_logging()

    assert len(shm_logger.handlers) == 1
    assert shm_logger.level == logging.INFO


def test_warning_and_info_carry_level_and_name(
    shm_logger: logging.Logger,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging()
    log = get_logger("shm.test.sample")

    log.info("hello")
    log.debug("hidden")
    log.warning("careful")

    err = capsys.readouterr().err
    assert "INFO shm.test.sample: hello" in err
    assert "WARNING shm.test.sample: careful" in err
    assert "hidden" not in err
