FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

# Install runtime dependencies first for optimal Docker layer caching
COPY pyproject.toml uv.lock* ./
RUN uv sync --no-dev --no-install-project

# Copy Building Vertical application, ontology, DDL, scripts, and Medallion ETL
COPY ontology/ ./ontology/
COPY db/ ./db/
COPY scripts/ ./scripts/
COPY src/ ./src/
COPY etl/ ./etl/

EXPOSE 8095

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
    CMD ["uv", "run", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8095/health', timeout=3)"]

CMD ["uv", "run", "uvicorn", "src.api:app", "--host", "0.0.0.0", "--port", "8095"]
