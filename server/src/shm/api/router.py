from fastapi import APIRouter

from shm.api.config.routes import router as config
from shm.api.presets.routes import router as presets
from shm.api.schedule.routes import router as schedule
from shm.api.setup.routes import router as setup
from shm.api.state.routes import router as state
from shm.api.ws.routes import router as ws
from shm.api.zones.routes import router as zones

api_router = APIRouter(prefix="/api")
for domain in (config, setup, state, zones, presets, schedule, ws):
    api_router.include_router(domain)
