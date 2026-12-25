# Stage 1: Build React + Vite + Tailwind v4 static bundle for MM — Media Medic
FROM node:22-bookworm-slim AS frontend-builder

WORKDIR /app

COPY package.json ./
RUN npm install --no-audit --no-fund --legacy-peer-deps

COPY index.html tsconfig.json vite.config.ts ./
COPY src ./src
COPY public ./public

RUN npm run build

# Stage 2: Python 3.12 FastAPI + FFmpeg multi-media runtime for MM — Media Medic
FROM python:3.12-slim-bookworm AS runtime

LABEL org.opencontainers.image.title="MM — Media Medic" \
      org.opencontainers.image.description="Local media organization, Folder Sovereignty music auditor, and Roku video hub for Jellyfin, Control4, Radarr, and Sonarr." \
      com.mediamedic.app="Media Medic" \
      com.mediamedic.short_name="MM"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=America/New_York \
    APP_NAME="Media Medic" \
    APP_SHORT="MM" \
    MEDIA_MEDIC_DB_PATH=/data/media_medic.db \
    MEDIA_MEDIC_STATIC_DIR=/app/static \
    MUSIC_ROOT=/media/music \
    MOVIES_ROOT=/media/movies \
    TV_ROOT=/media/tv \
    STAGING_ROOT=/staging \
    JELLYFIN_URL=http://jellyfin:8096 \
    JELLYFIN_MUSIC_LIB_ID=7e64e319657a9516ec78490da03edccb \
    RADARR_URL=http://radarr:7878 \
    SONARR_URL=http://sonarr:8989 \
    ARR_AUTO_REMUX_ON_IMPORT=false \
    RELOCATE_FILES_DEFAULT=false \
    EXTERNAL_ENRICHMENT_DEFAULT=false \
    MIN_FREE_SPACE_MULTIPLIER=1.15

# Install ffmpeg + ffprobe (AAC/AC3/EAC3/DTS/TrueHD/Opus decode & AC3/EAC3/AAC/H.264/HEVC encode), curl, tzdata
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg curl tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r ./backend/requirements.txt

COPY backend ./backend
COPY --from=frontend-builder /app/dist ./static

RUN mkdir -p /data /data/rollback_art /staging /media/music /media/movies /media/tv

EXPOSE 3090

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:3090/api/health || exit 1

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "3090"]
