FROM deepset/hayhooks:v2.2.0

RUN apt-get update && apt-get install -y --no-install-recommends curl build-essential \
    && rm -rf /var/lib/apt/lists/*

# Install uv
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /bin/

# Install the locked dependencies into the base image's existing venv (--inexact keeps hayhooks' own packages)
ENV UV_COMPILE_BYTECODE=1

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    UV_PROJECT_ENVIRONMENT=/opt/venv uv sync --locked --no-dev --inexact

COPY src/pipeline_wrappers /pipelines
COPY src/imports /python

ENV HAYHOOKS_PIPELINES_DIR=/pipelines
ENV HAYHOOKS_ADDITIONAL_PYTHON_PATH=/python

RUN adduser --disabled-password --gecos "" appuser
USER appuser

CMD ["hayhooks", "run", "--host", "0.0.0.0", "--workers", "8"]
