# syntax=docker/dockerfile:1
# ipcam service image: small, non-root, no dev/docs dependencies.

ARG PYTHON_VERSION=3.12

FROM ghcr.io/astral-sh/uv:0.9.24 AS uv

# ---------------------------------------------------------------- build
FROM python:${PYTHON_VERSION}-slim AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src

# Dependencies first so they are cached independently of source changes.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-default-groups --no-install-project

COPY README.md LICENSE ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-default-groups --no-editable

# ---------------------------------------------------------------- runtime
FROM python:${PYTHON_VERSION}-slim AS runtime
LABEL org.opencontainers.image.title="ipcam" \
      org.opencontainers.image.description="Ambient home safety monitoring" \
      org.opencontainers.image.source="https://github.com/hoanduy27/home_camera" \
      org.opencontainers.image.licenses="Apache-2.0"

RUN useradd --system --uid 10001 --no-create-home ipcam
COPY --from=build /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    IPCAM_CONFIG=/config/config.yaml

USER ipcam
WORKDIR /app
ENTRYPOINT ["ipcam"]
# Until the long-running `run` command lands (M2), default to validating config.
CMD ["check-config"]
