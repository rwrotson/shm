FROM python:3.14.10-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.12.24 /uv /bin/
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PYTHON_PREFERENCE=only-system
WORKDIR /app
COPY pyproject.toml uv.lock .python-version README.md ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project
COPY src ./src
# Installed into the venv rather than linked to src/, so the runtime stage needs only the venv.
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-editable

FROM python:3.14.10-slim
RUN groupadd --system --gid 10001 shm \
    && useradd --system --uid 10001 --gid shm --no-create-home --home-dir /app shm
WORKDIR /app
COPY --from=build --chown=10001:10001 /app/.venv /app/.venv
# The source-relative defaults only work from a checkout; compose overrides these.
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 SHM_CONFIG=/app/config/setup.toml SHM_DATA_ROOT=/app/data
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/state', timeout=2)"]
# Open /api/ws connections would otherwise hold a stop until Docker kills the container.
CMD ["uvicorn", "shm.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-server-header", "--timeout-graceful-shutdown", "3"]
