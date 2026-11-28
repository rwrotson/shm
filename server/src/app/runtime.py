from app.core.config import Setup, load_setup
from app.core.env import EnvSettings
from app.services.controller import Controller
from app.services.library import Library
from app.services.scheduler import Scheduler


class Runtime:
    """One instance per application; handlers receive its parts through FastAPI dependencies."""

    def __init__(self, env: EnvSettings, setup: Setup, library: Library) -> None:
        self.env = env
        self.setup = setup
        self.library = library
        self.controller = Controller(setup, library, env)
        self.scheduler = Scheduler(self.controller, env.tz)

    @classmethod
    def create(cls, env: EnvSettings) -> Runtime:
        """Load the setup and the library named by the environment."""
        setup = load_setup(env.shm_config)
        return cls(env, setup, Library.open(setup, env.shm_data))

    async def start(self) -> None:
        """Connect the controller and start the schedule."""
        await self.controller.start()
        self.scheduler.start()

    async def stop(self) -> None:
        """Stop the schedule and disconnect the controller."""
        self.scheduler.stop()
        await self.controller.stop()
