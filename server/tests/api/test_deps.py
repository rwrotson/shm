import inspect

import pytest

from shm.api import deps


@pytest.mark.parametrize(
    "name",
    [
        "get_host",
        "get_runtime",
        "get_socket_runtime",
        "get_controller",
        "get_panels",
        "get_presets",
        "get_schedule",
    ],
)
def test_dependencies_run_on_the_event_loop(name: str) -> None:
    """Sync dependencies hop to the threadpool and can resolve a stopped runtime."""
    assert inspect.iscoroutinefunction(getattr(deps, name))
