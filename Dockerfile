# syntax=docker/dockerfile:1

FROM node:22-alpine AS frontend-builder
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci --no-audit --no-fund
COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/public ./public
COPY frontend/src ./src
RUN npm run build


FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DOIT_ENV=production \
    DOIT_COOKIE_SECURE=true \
    DOIT_TRUST_PROXY_HEADERS=true \
    DOIT_DB_PATH=/data/doit_ai.db \
    PORT=8000

WORKDIR /app

RUN groupadd --system doit && useradd --system --gid doit --create-home doit \
    && mkdir -p /data && chown -R doit:doit /data /app

COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

COPY --chown=doit:doit backend ./backend
COPY --from=frontend-builder --chown=doit:doit /app/frontend/dist ./frontend/dist

VOLUME ["/data"]
EXPOSE 8000

USER doit

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/health', timeout=3)" || exit 1

STOPSIGNAL SIGTERM

CMD ["sh", "-c", "exec uvicorn backend.app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
