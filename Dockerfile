# Single production image: FastAPI serves /api and the built React app.
# Local Compose keeps using backend/Dockerfile and frontend/Dockerfile.
FROM node:22-alpine AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts
COPY frontend/ ./
RUN npm run build

FROM python:3.14-slim

# FORWARDED_ALLOW_IPS=*: only the hosting proxy (the Cloudflare tunnel) reaches the container, so its X-Forwarded-Proto is trusted.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    FRONTEND_DIST_DIR=/app/frontend_dist \
    FORWARDED_ALLOW_IPS=*

WORKDIR /app

COPY backend/requirements.txt .
RUN pip install -r requirements.txt \
    && useradd --create-home --uid 10001 app

COPY --chown=app:app backend/ .
COPY --from=frontend --chown=app:app /frontend/dist /app/frontend_dist

USER app

# Shell form so $PORT expands; exec hands SIGTERM straight to uvicorn.
CMD exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers
