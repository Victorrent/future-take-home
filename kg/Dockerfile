# API image — uvicorn serving the FastAPI app + the static single-page UI.
# Multi-stage with uv for a reproducible, lockfile-pinned install.
FROM python:3.11-slim AS base

# uv: fast, deterministic installs from uv.lock.
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install deps first (cache layer) from the lockfile, without the project.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

# Now the source + datasets + API + static UI + runtime policy docs.
COPY src ./src
COPY data ./data
COPY api ./api
COPY web ./web
COPY docs ./docs
RUN uv sync --frozen --no-dev

EXPOSE 8000

# Serve the API (which also mounts web/ as the static SPA at "/").
CMD ["uv", "run", "uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
