from fastapi import APIRouter

from app.api.config.routes import router as config
from app.api.presets.routes import router as presets
from app.api.schedule.routes import router as schedule
from app.api.state.routes import router as state
from app.api.ws.routes import router as ws
from app.api.zones.routes import router as zones

api_router = APIRouter(prefix="/api")
for domain in (config, state, zones, presets, schedule, ws):
    api_router.include_router(domain)
