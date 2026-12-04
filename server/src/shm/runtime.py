from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from shm.core.config import SETUP_FILE, ConfigError, Setup, load_setup
from shm.core.env import EnvSettings
from shm.services.controller import Controller
from shm.services.library import Library
from shm.services.mqtt import MqttFactory, paho_client
from shm.services.presets import PresetService
from shm.services.schedule import ScheduleService
from shm.services.scheduler import Scheduler


class Runtime:
    """One instance per application; handlers receive its parts through FastAPI dependencies."""

    def __init__(
        self,
        env: EnvSettings,
        setup: Setup,
        library: Library,
        *,
        mqtt_factory: MqttFactory = paho_client,
    ) -> None:
        try:
            schedule_tz = ZoneInfo(env.tz) if env.tz else None
        except (ValueError, ZoneInfoNotFoundError) as error:
            raise ConfigError(f"Invalid TZ {env.tz!r}: expected an IANA time zone name") from error

        self.env = env
        self.setup = setup
        self.library = library
        self.controller = Controller(setup, library, env, mqtt_factory=mqtt_factory)
        self.panels = self.controller.panels
        self.presets = PresetService(self.controller, library)
        self.schedule = ScheduleService(self.controller, library)
        self.scheduler = Scheduler(self.presets, self.controller, library, schedule_tz)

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
