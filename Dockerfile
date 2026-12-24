# Stage 1: Build React + Vite + Tailwind v4 static bundle
FROM node:22-bookworm-slim AS frontend-builder

WORKDIR /app

COPY package.json ./
RUN npm install --no-audit --no-fund

COPY index.html tsconfig.json vite.config.ts ./
COPY src ./src
COPY public ./public

RUN npm run build

# Stage 2: Python 3.12 FastAPI read-only music auditor runtime
FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=America/New_York \
    MUSIC_CURATOR_DB_PATH=/data/music_curator.db \
    MUSIC_CURATOR_STATIC_DIR=/app/static \
    MUSIC_CURATOR_ROOTS=jellyfin=/music/jellyfin,control4=/music/control4

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r ./backend/requirements.txt

COPY backend ./backend
COPY --from=frontend-builder /app/dist ./static

RUN mkdir -p /data /data/rollback_art

EXPOSE 3090

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:3090/api/health || exit 1

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "3090"]
