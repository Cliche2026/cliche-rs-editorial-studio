# Cliché Editorial Studio: dashboard (built once) + FastAPI API in one image.
FROM node:22-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    STUDIO_WEB_DIST=/app/web/dist STUDIO_STORAGE_DIR=/data/storage STUDIO_ENV=production
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core postgresql-client && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY api/requirements.txt api/requirements.txt
RUN pip install --no-cache-dir -r api/requirements.txt
COPY api/ api/
COPY db/ db/
COPY agents/ agents/
COPY brand/ brand/
COPY --from=web /web/dist web/dist
RUN useradd -r -u 10001 studio && mkdir -p /data/storage && chown -R studio /data
USER studio
WORKDIR /app/api
EXPOSE 8000
# migrations are idempotent and run on every start
CMD ["sh", "-c", "python -m app.migrate && python -m app.seed && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*'"]
