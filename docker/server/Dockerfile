# Free-threaded Python 3.15 (PEP 703, no GIL).
# Офіційного python:3.15t-* image нема — uv ставить freethreaded build
# через python-build-standalone. Multistage: build-essential лишається тільки
# у builder, runtime отримує чистий venv + інтерпретатор.

FROM debian:trixie-slim AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /uvx /bin/

# orjson дозволяє build на free-threaded Python тільки за explicit opt-in.
# Ми свідомо це вмикаємо.
ENV UV_PYTHON_PREFERENCE=only-managed \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON=3.15.3t \
    ORJSON_BUILD_FREETHREADED=1

RUN uv python install 3.15.3t

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-cache --no-install-project


FROM debian:trixie-slim

# ffmpeg decodes voice recordings to the raw audio realtime speech-to-text takes.
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates libssl3 tzdata ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /root/.local/share/uv/python /root/.local/share/uv/python
COPY --from=builder /app/.venv /app/.venv

ENV PYTHONUNBUFFERED=1 \
    PYTHON_GIL=0 \
    PATH=/app/.venv/bin:$PATH

# Runtime cwd = workspace (host repo mounts here); Codex CLI sidecar
# uses the same path so both processes see one source of truth.
WORKDIR /home/codex/workspace
COPY alembic.ini ./
COPY migrations/ ./migrations/
COPY app/ ./app/
COPY scripts/ ./scripts/
RUN chmod +x scripts/start-api.sh

EXPOSE 8000
# CMD, not ENTRYPOINT: the worker runs the same image with a command of its own.
CMD ["scripts/start-api.sh"]
