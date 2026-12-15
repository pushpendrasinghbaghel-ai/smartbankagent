# One image for every Python service (core-banking, MCP server, fraud-check, agent-api) plus the
# load generator and the evals CLI. docker-compose.yml picks the service with `command:`.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

RUN pip install uv

WORKDIR /app
# The uv workspace needs every member directory present to resolve the lockfile.
COPY pyproject.toml uv.lock ./
COPY packages packages
COPY services services
COPY loadgen loadgen
COPY evals evals
COPY scripts scripts
RUN uv sync --frozen --all-packages --no-dev

ENV PATH="/app/.venv/bin:${PATH}"

# Run unprivileged; /data holds the SQLite demo DB (mounted as a named volume).
RUN useradd --system --uid 10001 --home-dir /tmp app && mkdir -p /data && chown app /data
ENV HOME=/tmp
USER app
