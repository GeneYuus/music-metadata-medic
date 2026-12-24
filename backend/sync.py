from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import quote, urlparse

import httpx

from .models import JellyfinSyncResponse, SyncStatusResponse
from .scanner import parse_configured_roots
from .writer import is_mount_writable


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_jellyfin_url(raw_url: str) -> str:
    cleaned = raw_url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("JELLYFIN_URL must be a valid http:// or https:// base URL")
    return cleaned


def get_sync_status(conn: sqlite3.Connection) -> SyncStatusResponse:
    raw_url = os.environ.get("JELLYFIN_URL", "").strip()
    api_key = os.environ.get("JELLYFIN_API_KEY", "").strip()

    configured = False
    url_host: Optional[str] = None
    if raw_url and api_key:
        try:
            validated = _validate_jellyfin_url(raw_url)
            url_host = urlparse(validated).netloc
            configured = True
        except ValueError:
            configured = False

    roots = dict(parse_configured_roots())
    c4_path = roots.get("control4")
    c4_present = bool(c4_path and c4_path.exists() and c4_path.is_dir())
    c4_writable = is_mount_writable(c4_path) if c4_path else False

    last_row = conn.execute(
        "SELECT id, completed_at, started_at FROM execution_batches ORDER BY id DESC LIMIT 1"
    ).fetchone()

    return SyncStatusResponse(
        jellyfin_configured=configured,
        jellyfin_url_host=url_host,
        control4_mount_present=c4_present,
        control4_mount_writable=c4_writable,
        last_batch_id=int(last_row["id"]) if last_row else None,
        last_batch_at=(last_row["completed_at"] or last_row["started_at"]) if last_row else None,
    )


def trigger_jellyfin_refresh(
    *,
    jellyfin_url: Optional[str] = None,
    api_key: Optional[str] = None,
    timeout: float = 10.0,
    client: Optional[httpx.Client] = None,
) -> JellyfinSyncResponse:
    """
    Trigger a Jellyfin Music library refresh (targeting the Music virtual folder ID
    when discoverable, with graceful fallback to full POST /Library/Refresh).
    API credentials remain strictly server-side via environment variables.
    """
    raw_url = (jellyfin_url if jellyfin_url is not None else os.environ.get("JELLYFIN_URL", "")).strip()
    key = (api_key if api_key is not None else os.environ.get("JELLYFIN_API_KEY", "")).strip()

    if not raw_url or not key:
        raise ValueError(
            "Jellyfin sync is not configured. Set JELLYFIN_URL and JELLYFIN_API_KEY in D:\\Jellyserve\\.env."
        )

    base_url = _validate_jellyfin_url(raw_url)
    headers = {
        "X-Emby-Token": key,
        "Accept": "application/json",
    }

    owns_client = client is None
    http = client or httpx.Client(timeout=timeout)
    triggered_at = _utc_now()

    try:
        music_library_id: Optional[str] = None
        music_library_name: Optional[str] = None

        # 1. Attempt to locate the dedicated Music library virtual folder
        try:
            vf_resp = http.get(f"{base_url}/Library/VirtualFolders", headers=headers)
            if vf_resp.status_code == 200:
                folders = vf_resp.json()
                if isinstance(folders, list):
                    for folder in folders:
                        if not isinstance(folder, dict):
                            continue
                        col_type = str(folder.get("CollectionType") or "").lower()
                        name = str(folder.get("Name") or "")
                        item_id = folder.get("ItemId")
                        if item_id and (col_type == "music" or "music" in name.lower()):
                            music_library_id = str(item_id)
                            music_library_name = name or "Music"
                            break
        except httpx.HTTPError:
            music_library_id = None

        # 2. Target Music collection refresh if found, else fallback to full Library/Refresh
        if music_library_id:
            encoded_id = quote(music_library_id, safe="")
            refresh_resp = http.post(
                f"{base_url}/Items/{encoded_id}/Refresh",
                headers=headers,
                params={
                    "Recursive": "true",
                    "ImageRefreshMode": "Default",
                    "MetadataRefreshMode": "Default",
                    "ReplaceAllImages": "false",
                    "ReplaceAllMetadata": "false",
                },
            )
            if refresh_resp.status_code in {200, 204}:
                return JellyfinSyncResponse(
                    ok=True,
                    status_code=refresh_resp.status_code,
                    target="music_library",
                    library_id=music_library_id,
                    message=f"Triggered Jellyfin '{music_library_name}' library refresh (HTTP {refresh_resp.status_code}).",
                    triggered_at=triggered_at,
                )

        # Fallback: full Jellyfin library refresh
        full_resp = http.post(f"{base_url}/Library/Refresh", headers=headers)
        if full_resp.status_code in {200, 204}:
            return JellyfinSyncResponse(
                ok=True,
                status_code=full_resp.status_code,
                target="full_library",
                library_id=None,
                message=f"Triggered full Jellyfin library refresh (HTTP {full_resp.status_code}).",
                triggered_at=triggered_at,
            )

        raise RuntimeError(
            f"Jellyfin refresh returned HTTP {full_resp.status_code}"
        )
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Unable to reach Jellyfin server: {exc}") from exc
    finally:
        if owns_client:
            http.close()
