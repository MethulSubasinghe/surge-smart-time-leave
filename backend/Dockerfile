# Python 3.14 matches local development; every pinned requirement already installs from wheels on 3.14.
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt \
    && useradd --create-home --uid 10001 app

COPY --chown=app:app . .

USER app
EXPOSE 8000

# Trusted proxy IPs come from $FORWARDED_ALLOW_IPS (set in docker-compose.yml).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
