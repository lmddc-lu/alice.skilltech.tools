# syntax=docker/dockerfile:1

# ---------- Builder ----------
FROM python:3.13-slim-trixie AS builder

# Ref: https://docs.astral.sh/uv/guides/integration/docker/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_DEV=1 \
    UV_PYTHON_DOWNLOADS=0

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /bin/

WORKDIR /app

# The service is not a package (tool.uv.package = false): only dependencies are
# installed here, the source is copied into the runtime image.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked

# ---------- Runtime ----------
FROM python:3.13-slim-trixie

# One image for CPU and GPU hosts: the torch wheels bundle the CUDA libraries,
# only the driver comes from the host. Compose sets PII_DEVICE=cuda on GPU hosts.
ENV PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app/src \
    HF_HOME=/models \
    PII_DEVICE=cpu

# curl is required by the docker-compose healthcheck
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=builder /app/.venv /app/.venv
COPY ./src /app/src

RUN adduser --disabled-password --no-create-home --gecos "" appuser \
    && mkdir -p /models \
    && chown appuser:appuser /models
USER appuser

EXPOSE 8000
CMD ["uvicorn", "pii_filter.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
