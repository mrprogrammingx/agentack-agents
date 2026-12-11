# syntax=docker/dockerfile:1
# agentack-agents: the FastAPI build service (Milestone 3). Configured by .env at run time;
# no secret is ever part of the image.

# --- Build stage: install the locked dependencies and the project into /app/.venv. ---
FROM python:3.12-slim AS builder

# A pinned uv binary, copied in; it never reaches the final image.
COPY --from=ghcr.io/astral-sh/uv:0.11.21 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12 \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# Dependencies first, so a code change doesn't invalidate this layer. README.md is part of
# the package metadata. --frozen: exactly uv.lock; --no-dev: no pytest in the image.
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY agent ./agent
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

# --- Final stage: Python, the venv and the code. No uv, no compilers, no caches. ---
FROM python:3.12-slim

LABEL org.agentack.app="agentack-agents"

# Unprivileged runtime user. /data is created here and owned by it, so a fresh named
# volume copies that ownership on first use.
RUN groupadd --gid 10001 agent \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin agent \
    && mkdir -p /data \
    && chown 10001:10001 /data

WORKDIR /app

# The venv points at /app for the (editable) project. Both stay owned by root: the
# service user can't modify its own code. No time zones are used, so no tzdata check.
COPY --from=builder /app/.venv /app/.venv

# Chromium's headless shell and the system libraries and fonts it needs, for the drawn-page check
# (agent/render.py). Installed by root into a shared folder the service user can read; before the
# code, so a code change doesn't download it again.
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
# libatomic1: Playwright's bundled driver needs it and the slim image lacks it.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && /app/.venv/bin/playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/*

COPY agent ./agent

ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    AGENT_DATA_DIR=/data \
    AGENT_HOST=0.0.0.0 \
    AGENT_PORT=8100

USER 10001:10001
EXPOSE 8100

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8100/healthz', timeout=3)"]

CMD ["agentack-agents-service"]
