from __future__ import annotations

import json
import os
import shutil
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

try:
    import httpx
except ImportError:  # pragma: no cover - fallback when running unit tests without httpx
    httpx = None  # type: ignore[assignment]

from .config import RuntimeSettings, get_settings


def _is_dir_writable(path_obj: Path) -> bool:
    if not path_obj.exists() or not path_obj.is_dir():
        return False
    try:
        if hasattr(os, "statvfs"):
            st = os.statvfs(str(path_obj))
            st_rdonly = getattr(os, "ST_RDONLY", 1)
            if st.f_flag & st_rdonly:
                return False
    except OSError:
        return False
    return os.access(path_obj, os.W_OK)


def _extract_host(raw_url: str) -> Optional[str]:
    cleaned = raw_url.strip().rstrip("/")
    if not cleaned:
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return parsed.netloc


def _http_get_json(
    url: str,
    headers: dict[str, str],
    *,
    timeout: float = 2.0,
    client: Any = None,
) -> tuple[int, Any]:
    if client is not None:
        resp = client.get(url, headers=headers)
        data = resp.json() if resp.content else {}
        return int(resp.status_code), data

    if httpx is not None:
        with httpx.Client(timeout=timeout) as http:
            resp = http.get(url, headers=headers)
            data = resp.json() if resp.content else {}
            return int(resp.status_code), data

    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            data = json.loads(body.decode("utf-8")) if body else {}
            return int(resp.status), data
    except urllib.error.HTTPError as exc:
        return int(exc.code), {}


def _inspect_root(path_obj: Path) -> dict[str, Any]:
    exists = path_obj.exists() and path_obj.is_dir()
    readable = exists and os.access(path_obj, os.R_OK)
    writable = _is_dir_writable(path_obj) if exists else False
    free_gb: Optional[float] = None
    total_gb: Optional[float] = None
    if exists:
        try:
            usage = shutil.disk_usage(str(path_obj))
            free_gb = round(usage.free / (1024**3), 2)
            total_gb = round(usage.total / (1024**3), 2)
        except OSError:
            free_gb = None
            total_gb = None
    return {
        "path": path_obj.as_posix(),
        "exists": exists,
        "readable": readable,
        "writable": writable,
        "free_space_gb": free_gb,
        "total_space_gb": total_gb,
    }


def _probe_binary(name: str) -> dict[str, Any]:
    located = shutil.which(name)
    return {
        "available": bool(located),
        "path": located,
    }


def _probe_jellyfin(
    url: str,
    api_key: str,
    music_lib_id: str,
    *,
    timeout: float = 2.0,
    client: Any = None,
) -> dict[str, Any]:
    host = _extract_host(url)
    if not host or not api_key:
        return {
            "configured": False,
            "reachable": False,
            "url_host": host,
            "music_library_id": music_lib_id,
            "status": "unconfigured",
            "detail": "Set JELLYFIN_URL and JELLYFIN_API_KEY in .env",
        }

    base = url.strip().rstrip("/")
    headers = {
        "Authorization": f'MediaBrowser Token="{api_key}"',
        "Accept": "application/json",
    }
    try:
        status_code, data = _http_get_json(
            f"{base}/System/Info", headers, timeout=timeout, client=client
        )
        if status_code == 200:
            version = data.get("Version") if isinstance(data, dict) else None
            return {
                "configured": True,
                "reachable": True,
                "url_host": host,
                "music_library_id": music_lib_id,
                "status": "connected",
                "detail": f"Jellyfin {version}" if version else "Connected",
            }
        return {
            "configured": True,
            "reachable": False,
            "url_host": host,
            "music_library_id": music_lib_id,
            "status": "unreachable",
            "detail": f"HTTP {status_code}",
        }
    except Exception:
        return {
            "configured": True,
            "reachable": False,
            "url_host": host,
            "music_library_id": music_lib_id,
            "status": "unreachable",
            "detail": "Connection failed",
        }


def _probe_arr_service(
    service_name: str,
    url: str,
    api_key: str,
    *,
    timeout: float = 2.0,
    client: Any = None,
) -> dict[str, Any]:
    host = _extract_host(url)
    if not host or not api_key:
        return {
            "configured": False,
            "reachable": False,
            "url_host": host,
            "status": "unconfigured",
            "detail": f"Set {service_name.upper()}_URL and {service_name.upper()}_API_KEY in .env",
        }

    base = url.strip().rstrip("/")
    headers = {
        "X-Api-Key": api_key,
        "Accept": "application/json",
    }
    try:
        status_code, data = _http_get_json(
            f"{base}/api/v3/system/status", headers, timeout=timeout, client=client
        )
        if status_code == 200:
            version = data.get("version") if isinstance(data, dict) else None
            return {
                "configured": True,
                "reachable": True,
                "url_host": host,
                "status": "connected",
                "detail": f"{service_name} {version}" if version else "Connected",
            }
        return {
            "configured": True,
            "reachable": False,
            "url_host": host,
            "status": "unreachable",
            "detail": f"HTTP {status_code}",
        }
    except Exception:
        return {
            "configured": True,
            "reachable": False,
            "url_host": host,
            "status": "unreachable",
            "detail": "Connection failed",
        }


def build_system_info(
    *,
    settings: Optional[RuntimeSettings] = None,
    http_client: Any = None,
    probe_timeout: float = 2.0,
) -> dict[str, Any]:
    """
    Build the Pass 1 /api/system/info payload reporting MM identity, mount status,
    live free space in GB for media & staging drives, FFmpeg availability, and
    Jellyfin / Radarr / Sonarr reachability (strictly without exposing secrets).
    """
    cfg = settings or get_settings()

    roots_info = {
        "music": _inspect_root(cfg.music_root),
        "movies": _inspect_root(cfg.movies_root),
        "tv": _inspect_root(cfg.tv_root),
        "staging": _inspect_root(cfg.staging_root),
    }

    free_space_gb = {
        key: info["free_space_gb"] for key, info in roots_info.items()
    }

    integrations = {
        "jellyfin": _probe_jellyfin(
            cfg.jellyfin_url,
            cfg.jellyfin_api_key,
            cfg.jellyfin_music_lib_id,
            timeout=probe_timeout,
            client=http_client,
        ),
        "radarr": _probe_arr_service(
            "Radarr",
            cfg.radarr_url,
            cfg.radarr_api_key,
            timeout=probe_timeout,
            client=http_client,
        ),
        "sonarr": _probe_arr_service(
            "Sonarr",
            cfg.sonarr_url,
            cfg.sonarr_api_key,
            timeout=probe_timeout,
            client=http_client,
        ),
    }

    return {
        "app_name": cfg.app_name,
        "short_name": cfg.app_short,
        "version": cfg.version,
        "roots": roots_info,
        "free_space_gb": free_space_gb,
        "defaults": {
            "relocate_files": cfg.relocate_files_default,
            "external_enrichment": cfg.external_enrichment_default,
            "arr_auto_remux_on_import": cfg.arr_auto_remux_on_import,
            "min_free_space_multiplier": cfg.min_free_space_multiplier,
            "always_use_staging": cfg.always_use_staging,
            "staging_space_multiplier": cfg.staging_space_multiplier,
            "video_max_concurrency": cfg.video_max_concurrency,
            "video_transcode_hw_accel": cfg.video_transcode_hw_accel,
        },
        "binaries": {
            "ffmpeg": _probe_binary("ffmpeg"),
            "ffprobe": _probe_binary("ffprobe"),
        },
        "integrations": integrations,
    }
