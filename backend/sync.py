from __future__ import annotations

import asyncio
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen

try:
    import httpx  # type: ignore[import-not-found]

    HAS_HTTPX = True
except ImportError:  # pragma: no cover - stdlib-only environment fallback
    httpx = None  # type: ignore[assignment]
    HAS_HTTPX = False

try:
    from .models import Control4AckResponse, JellyfinSyncResponse, SyncStatusResponse

    HAS_MODELS = True
except ImportError:  # pragma: no cover
    Control4AckResponse = None  # type: ignore[assignment]
    JellyfinSyncResponse = None  # type: ignore[assignment]
    SyncStatusResponse = None  # type: ignore[assignment]
    HAS_MODELS = False

from .config import JELLYFIN_MUSIC_LIB_ID as DEFAULT_JELLYFIN_MUSIC_LIB_ID, get_settings
from .db import db_session, db_write_session, init_db
from .scanner import parse_configured_roots
from .writer import is_mount_writable

JellyfinScope = Literal["music", "movies", "tv"]

CONTROL4_SMB_PATH = r"\\192.168.10.178\Music"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_jellyfin_url(raw_url: str) -> str:
    cleaned = raw_url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("JELLYFIN_URL must be a valid http:// or https:// base URL")
    return cleaned


def _build_jellyfin_headers(api_key: str) -> dict[str, str]:
    """
    Build Jellyfin 12+ auth headers.
    Uses canonical `Authorization: MediaBrowser Token="..."` alongside `X-Emby-Token`
    for seamless compatibility with Jellyfin 10/11/12+.
    """
    return {
        "Authorization": f'MediaBrowser Token="{api_key}"',
        "X-Emby-Token": api_key,
        "Accept": "application/json",
    }


def _ensure_sync_state_row(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        INSERT OR IGNORE INTO sync_state (
            key, control4_dirty, control4_dirty_count, updated_at
        ) VALUES ('global', 0, 0, ?)
        """,
        (_utc_now(),),
    )


def _read_sync_state_row(conn: sqlite3.Connection) -> dict[str, Any]:
    _ensure_sync_state_row(conn)
    row = conn.execute(
        "SELECT * FROM sync_state WHERE key = 'global'"
    ).fetchone()
    if row is None:
        return {
            "control4_dirty": False,
            "control4_dirty_count": 0,
            "control4_last_dirty_at": None,
            "control4_last_ack_at": None,
            "jellyfin_last_refresh_at": None,
            "jellyfin_scan_state": None,
            "jellyfin_scan_progress_pct": None,
        }
    keys = set(row.keys())
    dirty_count = int(row["control4_dirty_count"] or 0) if "control4_dirty_count" in keys else int(row["control4_dirty"] or 0)
    return {
        "control4_dirty": bool(row["control4_dirty"]) or dirty_count > 0,
        "control4_dirty_count": dirty_count,
        "control4_last_dirty_at": row["control4_last_dirty_at"] if "control4_last_dirty_at" in keys else None,
        "control4_last_ack_at": row["control4_last_ack_at"] if "control4_last_ack_at" in keys else None,
        "jellyfin_last_refresh_at": row["jellyfin_last_refresh_at"] if "jellyfin_last_refresh_at" in keys else None,
        "jellyfin_scan_state": row["jellyfin_scan_state"] if "jellyfin_scan_state" in keys else None,
        "jellyfin_scan_progress_pct": row["jellyfin_scan_progress_pct"] if "jellyfin_scan_progress_pct" in keys else None,
    }


def increment_control4_dirty(
    db_path: Optional[Path] = None,
    *,
    delta: int = 1,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    """
    Increment `sync_state.control4_dirty_count` and update `control4_last_dirty_at`
    whenever a music tag write, folder rename/move, or rollback modifies files on disk.
    """
    inc = max(1, int(delta))
    now = _utc_now()

    def _apply(c: sqlite3.Connection) -> dict[str, Any]:
        _ensure_sync_state_row(c)
        c.execute(
            """
            UPDATE sync_state
            SET control4_dirty = 1,
                control4_dirty_count = COALESCE(control4_dirty_count, 0) + ?,
                control4_last_dirty_at = ?,
                updated_at = ?
            WHERE key = 'global'
            """,
            (inc, now, now),
        )
        return _read_sync_state_row(c)

    if conn is not None:
        return _apply(conn)

    init_db(db_path)
    with db_write_session(db_path) as write_conn:
        return _apply(write_conn)


def mark_control4_scanned(
    db_path: Optional[Path] = None,
    *,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    """
    Clear the Control4 SMB dirty-state reminder after the user runs
    Composer Pro -> Media -> Scan on \\192.168.10.178\\Music.
    """
    now = _utc_now()

    def _apply(c: sqlite3.Connection) -> dict[str, Any]:
        _ensure_sync_state_row(c)
        c.execute(
            """
            UPDATE sync_state
            SET control4_dirty = 0,
                control4_dirty_count = 0,
                control4_last_ack_at = ?,
                updated_at = ?
            WHERE key = 'global'
            """,
            (now, now),
        )
        state = _read_sync_state_row(c)
        return {
            "ok": True,
            "control4_dirty": False,
            "control4_dirty_count": 0,
            "control4_last_dirty_at": state["control4_last_dirty_at"],
            "control4_last_ack_at": now,
            "control4_smb_path": CONTROL4_SMB_PATH,
            "message": "Control4 SMB dirty-state cleared. Composer Pro Media scan acknowledged.",
        }

    if conn is not None:
        return _apply(conn)

    init_db(db_path)
    with db_write_session(db_path) as write_conn:
        return _apply(write_conn)


def _record_jellyfin_refresh(
    triggered_at: str,
    *,
    db_path: Optional[Path] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> None:
    def _apply(c: sqlite3.Connection) -> None:
        _ensure_sync_state_row(c)
        c.execute(
            """
            UPDATE sync_state
            SET jellyfin_last_refresh_at = ?, updated_at = ?
            WHERE key = 'global'
            """,
            (triggered_at, triggered_at),
        )

    if conn is not None:
        _apply(conn)
        return
    if db_path is not None:
        init_db(db_path)
        with db_write_session(db_path) as write_conn:
            _apply(write_conn)


def _stdlib_http_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    params: Optional[dict[str, str]] = None,
    timeout: float = 10.0,
) -> tuple[int, bytes]:
    full_url = f"{url}?{urlencode(params)}" if params else url
    req = Request(full_url, headers=headers, method=method.upper())
    try:
        with urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read()
    except HTTPError as exc:
        return int(exc.code), exc.read()
    except URLError as exc:
        raise RuntimeError(f"Unable to reach Jellyfin server: {exc.reason}") from exc


def poll_jellyfin_scan_status(
    *,
    jellyfin_url: Optional[str] = None,
    api_key: Optional[str] = None,
    timeout: float = 4.0,
    client: Optional[Any] = None,
) -> dict[str, Any]:
    """
    Poll `GET {JELLYFIN_URL}/ScheduledTasks` (`Scan Media Library` / `RefreshLibrary`)
    to expose live `state` (`Running`/`Idle`) and `progress_pct` without crashing on timeout.
    """
    raw_url = (jellyfin_url if jellyfin_url is not None else os.environ.get("JELLYFIN_URL", "")).strip()
    key = (api_key if api_key is not None else os.environ.get("JELLYFIN_API_KEY", "")).strip()

    if not raw_url or not key:
        return {
            "configured": False,
            "reachable": False,
            "state": "Unconfigured",
            "progress_pct": None,
            "task_name": "Scan Media Library",
            "last_execution_end_utc": None,
            "error": None,
        }

    try:
        base_url = _validate_jellyfin_url(raw_url)
    except ValueError as exc:
        return {
            "configured": False,
            "reachable": False,
            "state": "Invalid",
            "progress_pct": None,
            "task_name": "Scan Media Library",
            "last_execution_end_utc": None,
            "error": str(exc),
        }

    headers = _build_jellyfin_headers(key)
    tasks_payload: Any = None
    try:
        if client is not None or HAS_HTTPX:
            owns_client = client is None
            http = client or httpx.Client(timeout=timeout)
            try:
                resp = http.get(f"{base_url}/ScheduledTasks", headers=headers)
                if resp.status_code != 200:
                    return {
                        "configured": True,
                        "reachable": False,
                        "state": "Unknown",
                        "progress_pct": None,
                        "task_name": "Scan Media Library",
                        "last_execution_end_utc": None,
                        "error": f"ScheduledTasks returned HTTP {resp.status_code}",
                    }
                tasks_payload = resp.json()
            finally:
                if owns_client:
                    http.close()
        else:
            status_code, body = _stdlib_http_request(
                "GET", f"{base_url}/ScheduledTasks", headers=headers, timeout=timeout
            )
            if status_code != 200:
                return {
                    "configured": True,
                    "reachable": False,
                    "state": "Unknown",
                    "progress_pct": None,
                    "task_name": "Scan Media Library",
                    "last_execution_end_utc": None,
                    "error": f"ScheduledTasks returned HTTP {status_code}",
                }
            tasks_payload = json.loads(body.decode("utf-8") or "[]")
    except Exception as exc:
        return {
            "configured": True,
            "reachable": False,
            "state": "Unreachable",
            "progress_pct": None,
            "task_name": "Scan Media Library",
            "last_execution_end_utc": None,
            "error": str(exc),
        }

    scan_task: Optional[dict[str, Any]] = None
    if isinstance(tasks_payload, list):
        for item in tasks_payload:
            if not isinstance(item, dict):
                continue
            name = str(item.get("Name") or "")
            task_key = str(item.get("Key") or "")
            if task_key.lower() == "refreshlibrary" or "scan media library" in name.lower():
                scan_task = item
                break

    if scan_task is None:
        return {
            "configured": True,
            "reachable": True,
            "state": "Idle",
            "progress_pct": 0.0,
            "task_name": "Scan Media Library",
            "last_execution_end_utc": None,
            "error": None,
        }

    raw_state = str(scan_task.get("State") or "Idle")
    raw_pct = scan_task.get("CurrentProgressPercentage")
    progress_pct: Optional[float] = None
    if raw_pct is not None:
        try:
            progress_pct = round(float(raw_pct), 2)
        except (TypeError, ValueError):
            progress_pct = None
    elif raw_state.lower() == "idle":
        progress_pct = 0.0

    last_res = scan_task.get("LastExecutionResult")
    last_end = last_res.get("EndTimeUtc") if isinstance(last_res, dict) else None

    return {
        "configured": True,
        "reachable": True,
        "state": raw_state,
        "progress_pct": progress_pct,
        "task_name": str(scan_task.get("Name") or "Scan Media Library"),
        "last_execution_end_utc": str(last_end) if last_end else None,
        "error": None,
    }


async def async_poll_jellyfin_scan_status(
    *,
    jellyfin_url: Optional[str] = None,
    api_key: Optional[str] = None,
    timeout: float = 4.0,
    client: Optional[Any] = None,
) -> dict[str, Any]:
    """Non-blocking wrapper for polling Jellyfin ScheduledTasks without stalling FastAPI workers."""
    return await asyncio.to_thread(
        poll_jellyfin_scan_status,
        jellyfin_url=jellyfin_url,
        api_key=api_key,
        timeout=timeout,
        client=client,
    )


def build_sync_status_payload(
    conn: sqlite3.Connection,
    *,
    poll_jellyfin: bool = True,
    jellyfin_poll_result: Optional[dict[str, Any]] = None,
    client: Optional[Any] = None,
) -> dict[str, Any]:
    raw_url = os.environ.get("JELLYFIN_URL", "").strip()
    api_key = os.environ.get("JELLYFIN_API_KEY", "").strip()
    settings = get_settings()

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

    # Check both unified music_rollback_batches and legacy execution_batches
    last_batch_id: Optional[int] = None
    last_batch_at: Optional[str] = None
    try:
        mm_row = conn.execute(
            "SELECT id, completed_at, started_at, created_at FROM music_rollback_batches ORDER BY id DESC LIMIT 1"
        ).fetchone()
    except sqlite3.OperationalError:
        mm_row = None
    try:
        legacy_row = conn.execute(
            "SELECT id, completed_at, started_at FROM execution_batches ORDER BY id DESC LIMIT 1"
        ).fetchone()
    except sqlite3.OperationalError:
        legacy_row = None

    if mm_row is not None:
        last_batch_id = int(mm_row["id"])
        last_batch_at = mm_row["completed_at"] or mm_row["started_at"] or mm_row["created_at"]
    elif legacy_row is not None:
        last_batch_id = int(legacy_row["id"])
        last_batch_at = legacy_row["completed_at"] or legacy_row["started_at"]

    state_row = _read_sync_state_row(conn)

    jf_poll: dict[str, Any]
    if jellyfin_poll_result is not None:
        jf_poll = jellyfin_poll_result
    elif poll_jellyfin and configured:
        jf_poll = poll_jellyfin_scan_status(client=client)
    else:
        jf_poll = {
            "configured": configured,
            "reachable": False,
            "state": state_row["jellyfin_scan_state"] or ("Idle" if configured else "Unconfigured"),
            "progress_pct": state_row["jellyfin_scan_progress_pct"],
            "task_name": "Scan Media Library",
            "last_execution_end_utc": None,
            "error": None,
        }

    return {
        "jellyfin_configured": configured,
        "jellyfin_reachable": bool(jf_poll.get("reachable", False)),
        "jellyfin_url_host": url_host,
        "jellyfin_music_lib_id": settings.jellyfin_music_lib_id,
        "jellyfin_scan_state": str(jf_poll.get("state") or "Unknown"),
        "jellyfin_scan_progress_pct": jf_poll.get("progress_pct"),
        "jellyfin_last_refresh_at": state_row["jellyfin_last_refresh_at"],
        "jellyfin_error": jf_poll.get("error"),
        "control4_mount_present": c4_present,
        "control4_mount_writable": c4_writable,
        "control4_smb_path": CONTROL4_SMB_PATH,
        "control4_dirty": bool(state_row["control4_dirty"]),
        "control4_dirty_count": int(state_row["control4_dirty_count"]),
        "control4_last_dirty_at": state_row["control4_last_dirty_at"],
        "control4_last_ack_at": state_row["control4_last_ack_at"],
        "last_batch_id": last_batch_id,
        "last_batch_at": last_batch_at,
    }


def get_sync_status(
    conn: sqlite3.Connection,
    *,
    poll_jellyfin: bool = True,
    jellyfin_poll_result: Optional[dict[str, Any]] = None,
    client: Optional[Any] = None,
) -> Any:
    payload = build_sync_status_payload(
        conn,
        poll_jellyfin=poll_jellyfin,
        jellyfin_poll_result=jellyfin_poll_result,
        client=client,
    )
    if HAS_MODELS and SyncStatusResponse is not None:
        return SyncStatusResponse(**payload)
    return payload


def _match_virtual_folder_for_scope(folders: list[Any], scope: JellyfinScope) -> tuple[Optional[str], Optional[str]]:
    scope_lower = scope.lower()
    expected_types = {
        "music": {"music"},
        "movies": {"movies"},
        "tv": {"tvshows", "tv"},
    }.get(scope_lower, {scope_lower})

    for folder in folders:
        if not isinstance(folder, dict):
            continue
        col_type = str(folder.get("CollectionType") or "").lower()
        name = str(folder.get("Name") or "")
        item_id = folder.get("ItemId")
        if not item_id:
            continue
        if col_type in expected_types or scope_lower in name.lower():
            return str(item_id), name or scope.capitalize()
    return None, None


def trigger_jellyfin_refresh(
    *,
    scope: JellyfinScope = "music",
    jellyfin_url: Optional[str] = None,
    api_key: Optional[str] = None,
    library_id: Optional[str] = None,
    timeout: float = 10.0,
    client: Optional[Any] = None,
    db_path: Optional[Path] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> Any:
    """
    Trigger a Jellyfin 12+ targeted library refresh:
      POST {JELLYFIN_URL}/Items/{LIB_ID}/Refresh
        ?Recursive=true&MetadataRefreshMode=FullRefresh&ImageRefreshMode=Default
        &ReplaceAllMetadata=true&ReplaceAllImages=false
    Uses `Authorization: MediaBrowser Token="{JELLYFIN_API_KEY}"` (never exposed client-side).
    """
    if scope not in {"music", "movies", "tv"}:
        raise ValueError("scope must be one of 'music', 'movies', or 'tv'")

    raw_url = (jellyfin_url if jellyfin_url is not None else os.environ.get("JELLYFIN_URL", "")).strip()
    key = (api_key if api_key is not None else os.environ.get("JELLYFIN_API_KEY", "")).strip()

    if not raw_url or not key:
        raise ValueError(
            "Jellyfin sync is not configured. Set JELLYFIN_URL and JELLYFIN_API_KEY in D:\\Jellyserve\\.env."
        )

    base_url = _validate_jellyfin_url(raw_url)
    headers = _build_jellyfin_headers(key)
    triggered_at = _utc_now()

    refresh_params = {
        "Recursive": "true",
        "MetadataRefreshMode": "FullRefresh",
        "ImageRefreshMode": "Default",
        "ReplaceAllMetadata": "true",
        "ReplaceAllImages": "false",
    }

    # Resolve target library ID: explicit arg -> explicit env var -> VirtualFolders discovery
    env_lib_id = {
        "music": os.environ.get("JELLYFIN_MUSIC_LIB_ID", "").strip(),
        "movies": os.environ.get("JELLYFIN_MOVIES_LIB_ID", "").strip(),
        "tv": os.environ.get("JELLYFIN_TV_LIB_ID", "").strip(),
    }.get(scope, "")

    target_lib_id: Optional[str] = (library_id or "").strip() or env_lib_id or None
    target_lib_name: str = scope.capitalize()

    def _finish(ok: bool, status_code: int, target: str, lib_id: Optional[str], message: str) -> Any:
        if ok:
            _record_jellyfin_refresh(triggered_at, db_path=db_path, conn=conn)
        result_dict = {
            "ok": ok,
            "status_code": status_code,
            "target": target,
            "scope": scope,
            "library_id": lib_id,
            "message": message,
            "triggered_at": triggered_at,
        }
        if HAS_MODELS and JellyfinSyncResponse is not None:
            return JellyfinSyncResponse(**result_dict)
        return result_dict

    if client is not None or HAS_HTTPX:
        owns_client = client is None
        http = client or httpx.Client(timeout=timeout)
        try:
            if not target_lib_id:
                try:
                    vf_resp = http.get(f"{base_url}/Library/VirtualFolders", headers=headers)
                    if vf_resp.status_code == 200:
                        folders = vf_resp.json()
                        if isinstance(folders, list):
                            found_id, found_name = _match_virtual_folder_for_scope(folders, scope)
                            if found_id:
                                target_lib_id = found_id
                                target_lib_name = found_name or target_lib_name
                except Exception:
                    target_lib_id = DEFAULT_JELLYFIN_MUSIC_LIB_ID if scope == "music" else None

            if target_lib_id:
                encoded_id = quote(target_lib_id, safe="")
                refresh_resp = http.post(
                    f"{base_url}/Items/{encoded_id}/Refresh",
                    headers=headers,
                    params=refresh_params,
                )
                if refresh_resp.status_code in {200, 204}:
                    return _finish(
                        ok=True,
                        status_code=refresh_resp.status_code,
                        target=f"{scope}_library",
                        lib_id=target_lib_id,
                        message=(
                            f"Triggered Jellyfin '{target_lib_name}' FullRefresh "
                            f"(HTTP {refresh_resp.status_code})."
                        ),
                    )

            full_resp = http.post(f"{base_url}/Library/Refresh", headers=headers)
            if full_resp.status_code in {200, 204}:
                return _finish(
                    ok=True,
                    status_code=full_resp.status_code,
                    target="full_library",
                    lib_id=None,
                    message=f"Triggered full Jellyfin library refresh (HTTP {full_resp.status_code}).",
                )

            raise RuntimeError(f"Jellyfin refresh returned HTTP {full_resp.status_code}")
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"Unable to reach Jellyfin server: {exc}") from exc
        finally:
            if owns_client:
                http.close()

    # Pure-stdlib urllib fallback when httpx is not installed
    if not target_lib_id:
        try:
            vf_code, vf_body = _stdlib_http_request(
                "GET", f"{base_url}/Library/VirtualFolders", headers=headers, timeout=timeout
            )
            if vf_code == 200:
                folders = json.loads(vf_body.decode("utf-8") or "[]")
                if isinstance(folders, list):
                    found_id, found_name = _match_virtual_folder_for_scope(folders, scope)
                    if found_id:
                        target_lib_id = found_id
                        target_lib_name = found_name or target_lib_name
        except Exception:
            target_lib_id = DEFAULT_JELLYFIN_MUSIC_LIB_ID if scope == "music" else None

    if target_lib_id:
        encoded_id = quote(target_lib_id, safe="")
        code, _ = _stdlib_http_request(
            "POST",
            f"{base_url}/Items/{encoded_id}/Refresh",
            headers=headers,
            params=refresh_params,
            timeout=timeout,
        )
        if code in {200, 204}:
            return _finish(
                ok=True,
                status_code=code,
                target=f"{scope}_library",
                lib_id=target_lib_id,
                message=f"Triggered Jellyfin '{target_lib_name}' FullRefresh (HTTP {code}).",
            )

    full_code, _ = _stdlib_http_request(
        "POST", f"{base_url}/Library/Refresh", headers=headers, timeout=timeout
    )
    if full_code in {200, 204}:
        return _finish(
            ok=True,
            status_code=full_code,
            target="full_library",
            lib_id=None,
            message=f"Triggered full Jellyfin library refresh (HTTP {full_code}).",
        )
    raise RuntimeError(f"Jellyfin refresh returned HTTP {full_code}")


async def async_trigger_jellyfin_refresh(
    *,
    scope: JellyfinScope = "music",
    jellyfin_url: Optional[str] = None,
    api_key: Optional[str] = None,
    library_id: Optional[str] = None,
    timeout: float = 10.0,
    client: Optional[Any] = None,
    db_path: Optional[Path] = None,
) -> Any:
    return await asyncio.to_thread(
        trigger_jellyfin_refresh,
        scope=scope,
        jellyfin_url=jellyfin_url,
        api_key=api_key,
        library_id=library_id,
        timeout=timeout,
        client=client,
        db_path=db_path,
    )


def trigger_jellyfin_video_refresh(
    *,
    scope: Literal["movies", "tv"] = "movies",
    item_id: Optional[str] = None,
    jellyfin_url: Optional[str] = None,
    api_key: Optional[str] = None,
    timeout: float = 10.0,
    client: Optional[Any] = None,
    db_path: Optional[Path] = None,
) -> dict[str, Any]:
    """
    Targeted post-swap Jellyfin refresh for remuxed/rolled-back Movies or TV items:
      POST {JELLYFIN_URL}/Items/{item_id}/Refresh
        ?MetadataRefreshMode=Default&ReplaceAllMetadata=false
    Falls back to the Movies/TV virtual folder ID or `/Library/Refresh` when no specific
    Jellyfin item ID is known. Never throws on unconfigured Jellyfin instances.
    """
    raw_url = (jellyfin_url if jellyfin_url is not None else os.environ.get("JELLYFIN_URL", "")).strip()
    key = (api_key if api_key is not None else os.environ.get("JELLYFIN_API_KEY", "")).strip()
    if not raw_url or not key:
        return {
            "ok": False,
            "skipped": True,
            "service": "jellyfin",
            "scope": scope,
            "reason": "Jellyfin not configured",
        }

    try:
        base_url = _validate_jellyfin_url(raw_url)
    except ValueError as exc:
        return {
            "ok": False,
            "skipped": False,
            "service": "jellyfin",
            "scope": scope,
            "error": str(exc),
        }

    headers = _build_jellyfin_headers(key)
    triggered_at = _utc_now()
    refresh_params = {
        "MetadataRefreshMode": "Default",
        "ReplaceAllMetadata": "false",
    }

    env_lib_id = (
        os.environ.get("JELLYFIN_MOVIES_LIB_ID", "").strip()
        if scope == "movies"
        else os.environ.get("JELLYFIN_TV_LIB_ID", "").strip()
    )
    target_id = (item_id or "").strip() or env_lib_id or None

    try:
        if client is not None or HAS_HTTPX:
            owns_client = client is None
            http = client or httpx.Client(timeout=timeout)
            try:
                if not target_id:
                    try:
                        vf_resp = http.get(f"{base_url}/Library/VirtualFolders", headers=headers)
                        if vf_resp.status_code == 200:
                            folders = vf_resp.json()
                            if isinstance(folders, list):
                                found_id, _ = _match_virtual_folder_for_scope(folders, scope)
                                if found_id:
                                    target_id = found_id
                    except Exception:
                        target_id = None

                if target_id:
                    encoded_id = quote(target_id, safe="")
                    resp = http.post(
                        f"{base_url}/Items/{encoded_id}/Refresh",
                        headers=headers,
                        params=refresh_params,
                    )
                    if resp.status_code in {200, 204}:
                        _record_jellyfin_refresh(triggered_at, db_path=db_path)
                        return {
                            "ok": True,
                            "skipped": False,
                            "service": "jellyfin",
                            "scope": scope,
                            "item_id": target_id,
                            "status_code": int(resp.status_code),
                            "triggered_at": triggered_at,
                        }

                full_resp = http.post(f"{base_url}/Library/Refresh", headers=headers)
                if full_resp.status_code in {200, 204}:
                    _record_jellyfin_refresh(triggered_at, db_path=db_path)
                    return {
                        "ok": True,
                        "skipped": False,
                        "service": "jellyfin",
                        "scope": scope,
                        "item_id": None,
                        "status_code": int(full_resp.status_code),
                        "triggered_at": triggered_at,
                    }
                return {
                    "ok": False,
                    "skipped": False,
                    "service": "jellyfin",
                    "scope": scope,
                    "status_code": int(full_resp.status_code),
                    "error": f"Jellyfin returned HTTP {full_resp.status_code}",
                }
            finally:
                if owns_client:
                    http.close()

        if not target_id:
            try:
                vf_code, vf_body = _stdlib_http_request(
                    "GET", f"{base_url}/Library/VirtualFolders", headers=headers, timeout=timeout
                )
                if vf_code == 200:
                    folders = json.loads(vf_body.decode("utf-8") or "[]")
                    if isinstance(folders, list):
                        found_id, _ = _match_virtual_folder_for_scope(folders, scope)
                        if found_id:
                            target_id = found_id
            except Exception:
                target_id = None

        if target_id:
            encoded_id = quote(target_id, safe="")
            code, _ = _stdlib_http_request(
                "POST",
                f"{base_url}/Items/{encoded_id}/Refresh",
                headers=headers,
                params=refresh_params,
                timeout=timeout,
            )
            if code in {200, 204}:
                _record_jellyfin_refresh(triggered_at, db_path=db_path)
                return {
                    "ok": True,
                    "skipped": False,
                    "service": "jellyfin",
                    "scope": scope,
                    "item_id": target_id,
                    "status_code": code,
                    "triggered_at": triggered_at,
                }

        full_code, _ = _stdlib_http_request(
            "POST", f"{base_url}/Library/Refresh", headers=headers, timeout=timeout
        )
        if full_code in {200, 204}:
            _record_jellyfin_refresh(triggered_at, db_path=db_path)
            return {
                "ok": True,
                "skipped": False,
                "service": "jellyfin",
                "scope": scope,
                "item_id": None,
                "status_code": full_code,
                "triggered_at": triggered_at,
            }
        return {
            "ok": False,
            "skipped": False,
            "service": "jellyfin",
            "scope": scope,
            "status_code": full_code,
            "error": f"Jellyfin returned HTTP {full_code}",
        }
    except Exception as exc:
        return {
            "ok": False,
            "skipped": False,
            "service": "jellyfin",
            "scope": scope,
            "error": str(exc),
        }


__all__ = [
    "CONTROL4_SMB_PATH",
    "JellyfinScope",
    "async_poll_jellyfin_scan_status",
    "async_trigger_jellyfin_refresh",
    "build_sync_status_payload",
    "get_sync_status",
    "increment_control4_dirty",
    "mark_control4_scanned",
    "poll_jellyfin_scan_status",
    "trigger_jellyfin_refresh",
    "trigger_jellyfin_video_refresh",
]
