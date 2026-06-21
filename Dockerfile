FROM python:3.11-slim

WORKDIR /app

# Dependency metadata + source (only what the server package needs at runtime).
COPY pyproject.toml ./
COPY brain/ ./brain/
COPY cortex/ ./cortex/
COPY integrations/ ./integrations/

# Pull the server + postgres extras declared in pyproject (fastapi/uvicorn/
# httpx/websockets/asyncpg). The brain/cortex code itself is imported from /app.
RUN pip install --no-cache-dir ".[server,postgres]"

ENV BRAIN_TICK_SECONDS=30
EXPOSE 8080

# Shell form so the host-injected $PORT expands (Railway/Fly/Render set PORT).
CMD ["sh", "-c", "uvicorn brain.server:app --host 0.0.0.0 --port ${PORT:-8080}"]
