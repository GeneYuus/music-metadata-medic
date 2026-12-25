from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return default


def resolve_music_root() -> Path:
    """Resolve MUSIC_ROOT with graceful fallback to legacy /music/jellyfin alias."""
    explicit = os.getenv("MUSIC_ROOT", "").strip()
    if explicit:
        return Path(explicit)
    primary = Path("/media/music")
    legacy = Path("/music/jellyfin")
    if primary.exists():
        return primary
    if legacy.exists():
        return legacy
    return primary


def resolve_db_path() -> Path:
    """Resolve SQLite WAL database path with backwards-compatible env fallback."""
    raw = (
        os.getenv("MEDIA_MEDIC_DB_PATH", "").strip()
        or os.getenv("MUSIC_CURATOR_DB_PATH", "").strip()
        or "/data/media_medic.db"
    )
    return Path(raw)


def resolve_static_dir() -> Path:
    raw = (
        os.getenv("MEDIA_MEDIC_STATIC_DIR", "").strip()
        or os.getenv("MUSIC_CURATOR_STATIC_DIR", "").strip()
        or "/app/static"
    )
    return Path(raw)


# Canonical Pass 1 module-level configuration constants
APP_NAME: str = os.getenv("APP_NAME", "Media Medic")
APP_SHORT: str = os.getenv("APP_SHORT", "MM")
APP_VERSION: str = "1.0.0-pass1"

MUSIC_ROOT: Path = resolve_music_root()
MOVIES_ROOT: Path = Path(os.getenv("MOVIES_ROOT", "/media/movies"))
TV_ROOT: Path = Path(os.getenv("TV_ROOT", "/media/tv"))
STAGING_ROOT: Path = Path(os.getenv("STAGING_ROOT", "/staging"))
DB_PATH: Path = resolve_db_path()

JELLYFIN_URL: str = os.getenv("JELLYFIN_URL", "http://jellyfin:8096")
JELLYFIN_API_KEY: str = os.getenv("JELLYFIN_API_KEY", "")
JELLYFIN_MUSIC_LIB_ID: str = os.getenv(
    "JELLYFIN_MUSIC_LIB_ID", "7e64e319657a9516ec78490da03edccb"
)

RADARR_URL: str = os.getenv("RADARR_URL", "http://radarr:7878")
RADARR_API_KEY: str = os.getenv("RADARR_API_KEY", "")
SONARR_URL: str = os.getenv("SONARR_URL", "http://sonarr:8989")
SONARR_API_KEY: str = os.getenv("SONARR_API_KEY", "")
DEFAULT_ARR_PATH_MAPS: str = (
    "/movies=/media/movies,"
    "/data/media/movies=/media/movies,"
    "/tv=/media/tv,"
    "/data/media/tv=/media/tv"
)


def parse_arr_path_maps(raw: str | None) -> list[tuple[str, str]]:
    """Parse comma-separated `arr_prefix=mm_prefix` pairs, longest prefix first."""
    text = (raw or "").strip() or DEFAULT_ARR_PATH_MAPS
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for entry in text.split(","):
        cleaned = entry.strip()
        if not cleaned or "=" not in cleaned:
            continue
        src, dst = cleaned.split("=", 1)
        src_norm = src.strip().replace("\\", "/").rstrip("/")
        dst_norm = dst.strip().replace("\\", "/").rstrip("/")
        if not src_norm or not dst_norm:
            continue
        pair = (src_norm, dst_norm)
        if pair not in seen:
            seen.add(pair)
            pairs.append(pair)
    pairs.sort(key=lambda item: len(item[0]), reverse=True)
    return pairs


def _env_foreign_default_audio(default: str = "original") -> str:
    raw = os.getenv("FOREIGN_DEFAULT_AUDIO", default).strip().lower()
    return raw if raw in {"original", "english"} else default


def _env_int(name: str, default: int, *, min_value: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(min_value, int(raw.strip()))
    except ValueError:
        return default


def _env_hw_accel(default: str = "cpu") -> str:
    raw = os.getenv("VIDEO_TRANSCODE_HW_ACCEL", default).strip().lower()
    return raw if raw in {"cpu", "nvenc", "qsv"} else default


ARR_WEBHOOK_SECRET: str = os.getenv("ARR_WEBHOOK_SECRET", "")
ARR_PATH_MAPS: str = os.getenv("ARR_PATH_MAPS", DEFAULT_ARR_PATH_MAPS)
FOREIGN_DEFAULT_AUDIO: str = _env_foreign_default_audio("original")
KEEP_LOSSLESS_AUDIO_DEFAULT: bool = _env_bool("KEEP_LOSSLESS_AUDIO_DEFAULT", False)

ARR_AUTO_REMUX_ON_IMPORT: bool = _env_bool("ARR_AUTO_REMUX_ON_IMPORT", False)
RELOCATE_FILES_DEFAULT: bool = _env_bool("RELOCATE_FILES_DEFAULT", False)
EXTERNAL_ENRICHMENT_DEFAULT: bool = _env_bool("EXTERNAL_ENRICHMENT_DEFAULT", False)
MIN_FREE_SPACE_MULTIPLIER: float = _env_float("MIN_FREE_SPACE_MULTIPLIER", 1.15)
ALWAYS_USE_STAGING: bool = os.getenv("ALWAYS_USE_STAGING", "true").lower() == "true"
STAGING_SPACE_MULTIPLIER: float = _env_float("STAGING_SPACE_MULTIPLIER", 2.1)
VIDEO_MAX_CONCURRENCY: int = _env_int("VIDEO_MAX_CONCURRENCY", 1, min_value=1)
VIDEO_TRANSCODE_HW_ACCEL: str = _env_hw_accel("cpu")


@dataclass(frozen=True)
class RuntimeSettings:
    app_name: str
    app_short: str
    version: str
    music_root: Path
    movies_root: Path
    tv_root: Path
    staging_root: Path
    db_path: Path
    jellyfin_url: str
    jellyfin_api_key: str
    jellyfin_music_lib_id: str
    radarr_url: str
    radarr_api_key: str
    sonarr_url: str
    sonarr_api_key: str
    arr_webhook_secret: str
    arr_path_maps: tuple[tuple[str, str], ...]
    foreign_default_audio: str
    keep_lossless_audio_default: bool
    arr_auto_remux_on_import: bool
    relocate_files_default: bool
    external_enrichment_default: bool
    min_free_space_multiplier: float
    always_use_staging: bool = True
    staging_space_multiplier: float = 2.1
    video_max_concurrency: int = 1
    video_transcode_hw_accel: str = "cpu"


def get_settings() -> RuntimeSettings:
    """Read live environment settings (supports runtime overrides and test monkeypatching)."""
    return RuntimeSettings(
        app_name=os.getenv("APP_NAME", "Media Medic"),
        app_short=os.getenv("APP_SHORT", "MM"),
        version=APP_VERSION,
        music_root=resolve_music_root(),
        movies_root=Path(os.getenv("MOVIES_ROOT", "/media/movies")),
        tv_root=Path(os.getenv("TV_ROOT", "/media/tv")),
        staging_root=Path(os.getenv("STAGING_ROOT", "/staging")),
        db_path=resolve_db_path(),
        jellyfin_url=os.getenv("JELLYFIN_URL", "http://jellyfin:8096").strip(),
        jellyfin_api_key=os.getenv("JELLYFIN_API_KEY", "").strip(),
        jellyfin_music_lib_id=os.getenv(
            "JELLYFIN_MUSIC_LIB_ID", "7e64e319657a9516ec78490da03edccb"
        ).strip(),
        radarr_url=os.getenv("RADARR_URL", "http://radarr:7878").strip(),
        radarr_api_key=os.getenv("RADARR_API_KEY", "").strip(),
        sonarr_url=os.getenv("SONARR_URL", "http://sonarr:8989").strip(),
        sonarr_api_key=os.getenv("SONARR_API_KEY", "").strip(),
        arr_webhook_secret=os.getenv("ARR_WEBHOOK_SECRET", "").strip(),
        arr_path_maps=tuple(parse_arr_path_maps(os.getenv("ARR_PATH_MAPS"))),
        foreign_default_audio=_env_foreign_default_audio("original"),
        keep_lossless_audio_default=_env_bool("KEEP_LOSSLESS_AUDIO_DEFAULT", False),
        arr_auto_remux_on_import=_env_bool("ARR_AUTO_REMUX_ON_IMPORT", False),
        relocate_files_default=_env_bool("RELOCATE_FILES_DEFAULT", False),
        external_enrichment_default=_env_bool("EXTERNAL_ENRICHMENT_DEFAULT", False),
        min_free_space_multiplier=_env_float("MIN_FREE_SPACE_MULTIPLIER", 1.15),
        always_use_staging=_env_bool("ALWAYS_USE_STAGING", True),
        staging_space_multiplier=_env_float("STAGING_SPACE_MULTIPLIER", 2.1),
        video_max_concurrency=_env_int("VIDEO_MAX_CONCURRENCY", 1, min_value=1),
        video_transcode_hw_accel=_env_hw_accel("cpu"),
    )
