FROM ghcr.io/astral-sh/uv:0.13.7 AS uv

FROM python:3.12-slim

COPY --from=uv /uv /uvx /bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# Resolve and install runtime dependencies from the lockfile. This layer is
# cached independently of the application source code.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY . .
RUN chmod 755 docker-entrypoint.sh \
    && chmod -R a+rX /app \
    && useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/instance /data \
    && chown -R appuser:appuser /app/instance /data

ENV PATH=/app/.venv/bin:$PATH

USER appuser

EXPOSE 8000
ENTRYPOINT ["./docker-entrypoint.sh"]
