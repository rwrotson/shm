import asyncio
from collections.abc import Callable
from contextlib import suppress
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from shm.core.config import SETUP_FILE, ConfigError, Setup, load_setup, save_setup
from shm.core.env import EnvSettings
from shm.core.errors import LibraryWriteError
from shm.core.logs import get_logger
from shm.services.controller import Controller
from shm.services.library import Library
from shm.services.mqtt import MqttFactory, paho_client
from shm.services.presets import PresetService
from shm.services.schedule import ScheduleService
from shm.services.scheduler import Scheduler

log = get_logger(__name__)


class Runtime:
    """One setup's services; handlers receive its parts through FastAPI dependencies.

    A `RuntimeHost` replaces it when the setup changes; `previous` is the runtime it replaces.
    """

    def __init__(
        self,
        env: EnvSettings,
        setup: Setup,
        library: Library,
        *,
        mqtt_factory: MqttFactory = paho_client,
        previous: Runtime | None = None,
    ) -> None:
        try:
            schedule_tz = ZoneInfo(env.tz) if env.tz else None
        except (ValueError, ZoneInfoNotFoundError) as error:
            raise ConfigError(f"Invalid TZ {env.tz!r}: expected an IANA time zone name") from error

        self.env = env
        self.setup = setup
        self.library = library
        self.mqtt_factory = mqtt_factory
        self.controller: Controller = Controller(
            setup,
            library,
            env,
            mqtt_factory=mqtt_factory,
            previous=None if previous is None else previous.controller.zones,
            window=None if previous is None else previous.controller.transport.window,
        )
        self.panels = self.controller.panels
        self.presets = PresetService(self.controller, library)
        self.schedule = ScheduleService(self.controller, library)
        self.scheduler: Scheduler = Scheduler(
            self.presets,
            self.controller,
            library,
            schedule_tz,
            executed=() if previous is None else previous.scheduler.executed(),
        )

    @classmethod
    def create(cls, env: EnvSettings) -> Runtime:
        """Load the setup (setup.json in the data directory, else the TOML) and the library."""
        setup = load_setup(env.shm_config, env.data_directory / SETUP_FILE)
        return cls(env, setup, Library.open(setup, env.data_directory))

    async def start(self) -> None:
        """Connect the controller and start the schedule."""
        await self.controller.start()
        self.scheduler.start()

    async def stop(self) -> None:
        """Stop the schedule and disconnect the controller."""
        try:
            await self.scheduler.stop()
        finally:
            await self.controller.stop()


class RuntimeHost:
    """Holds the application's current runtime and rebuilds it when the setup changes."""

    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime
        self.started = False
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        """Start the current runtime."""
        async with self._lock:
            await self.runtime.start()
            self.started = True

    async def stop(self) -> None:
        """Stop the current runtime."""
        async with self._lock:
            self.started = False
            await self.runtime.stop()

    async def update(self, change: Callable[[Setup], Setup]) -> Runtime:
        """Apply `change` to the current setup and replace the runtime with the result.

        `change` runs under the lock, so concurrent edits apply one after another; its errors
        leave everything unchanged.
        """
        async with self._lock:
            return await self._replace(change(self.runtime.setup))

    async def replace(self, setup: Setup) -> Runtime:
        """Save the setup and rebuild the runtime around it."""
        async with self._lock:
            return await self._replace(setup)

    async def _replace(self, setup: Setup) -> Runtime:
        old = self.runtime
        if setup == old.setup:
            return old
        env = old.env
        directory = env.data_directory
        # A pure read first: a malformed or unreadable library fails the change before anything
        # is written or stopped. It is reopened after the stop to pick up the final file.
        try:
            Library.open(setup, directory)
        except (OSError, ConfigError) as error:
            log.exception("Failed to read the library")
            raise LibraryWriteError("Could not read the scene library") from error
        try:
            save_setup(directory / SETUP_FILE, setup)
        except OSError as error:
            log.exception("Failed to save the setup")
            raise LibraryWriteError("Could not save the setup") from error
        # The old controller closes its panels' sockets, so they reconnect to the new instance.
        await old.stop()
        library = Library.open(setup, directory)
        if library.path is not None and library.path.exists():
            # Drop deleted scenes and devices from the file too; save() logs a failure.
            with suppress(LibraryWriteError):
                library.save()
        runtime = Runtime(env, setup, library, mqtt_factory=old.mqtt_factory, previous=old)
        self.runtime = runtime
        if self.started:
            await runtime.start()
        runtime.controller.drop_groups(_zigbee_groups(old.setup) - _zigbee_groups(setup))
        log.info("Setup changed: %d scenes", len(setup.scenes))
        return runtime


def _zigbee_groups(setup: Setup) -> set[str]:
    """Every Zigbee2MQTT group the setup wants: scene groups and part groups."""
    return {
        group
        for scene in setup.scenes
        if scene.kind == "zigbee"
        for group in (scene.topic, *(name for name, _ in scene.part_groups))
    }
