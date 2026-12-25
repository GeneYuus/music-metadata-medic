from __future__ import annotations

import hmac
import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence
from urllib.parse import urlparse

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

from .config import RuntimeSettings, get_settings
from .db import db_session, db_write_session, get_db_path, init_db
from .foreign_detector import classify_video_origin, normalize_language_code
from .video_auditor import (
    ProbeFn,
    _load_streams_for_file,
    evaluate_video_and_build_plan,
    inspect_and_upsert_video_file,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_http_url(raw_url: str, service_name: str) -> str:
    cleaned = raw_url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"{service_name} URL must be a valid http:// or https:// endpoint")
    return cleaned


def verify_webhook_secret(
    headers: Mapping[str, str],
    *,
    settings: Optional[RuntimeSettings] = None,
) -> bool:
    """
    Verify optional shared webhook secret using constant-time comparison.
    When ARR_WEBHOOK_SECRET is unset/blank, local Docker network webhooks are permitted.
    """
    cfg = settings or get_settings()
    expected = cfg.arr_webhook_secret.strip()
    if not expected:
        return True

    lowered = {str(k).lower(): str(v).strip() for k, v in headers.items()}
    candidate = (
        lowered.get("x-mm-webhook-secret")
        or lowered.get("x-webhook-secret")
        or lowered.get("x-api-key")
        or ""
    )
    if not candidate:
        auth = lowered.get("authorization", "")
        if auth.lower().startswith("bearer "):
            candidate = auth[7:].strip()

    if not candidate or not hmac.compare_digest(candidate, expected):
        raise PermissionError("Invalid or missing webhook secret")
    return True


def map_arr_path(
    raw_path: str,
    *,
    library_type: str,
    settings: Optional[RuntimeSettings] = None,
    enforce_confinement: bool = True,
) -> Path:
    """
    Translate a Radarr/Sonarr container path into Media Medic's local library path via
    ARR_PATH_MAPS, then normalize and enforce strict confinement inside the target root.
    """
    cfg = settings or get_settings()
    if not raw_path or not raw_path.strip():
        raise ValueError("Incoming Arr file path is empty")

    normalized = raw_path.strip().replace("\\", "/")
    if "\x00" in normalized:
        raise ValueError("Invalid null byte in file path")

    target_root = cfg.movies_root if library_type == "movie" else cfg.tv_root
    canonical_default_root = "/media/movies" if library_type == "movie" else "/media/tv"

    # Step 1: Apply configured ARR_PATH_MAPS (longest prefix first)
    mapped = normalized
    for src_prefix, dst_prefix in cfg.arr_path_maps:
        if normalized == src_prefix:
            mapped = dst_prefix
            break
        if normalized.startswith(src_prefix + "/"):
            mapped = dst_prefix + normalized[len(src_prefix) :]
            break

    # Step 2: If mapped lands under canonical /media/movies or /media/tv while runtime
    # movies_root/tv_root is overridden (e.g. temp dir in tests), remap to target_root.
    target_root_posix = target_root.as_posix().rstrip("/")
    if mapped == canonical_default_root:
        mapped = target_root_posix
    elif mapped.startswith(canonical_default_root + "/"):
        mapped = target_root_posix + mapped[len(canonical_default_root) :]

    # Normalize lexical path segments to eliminate `..` traversal
    resolved = Path(os.path.normpath(mapped))
    root_norm = Path(os.path.normpath(target_root.as_posix()))

    if enforce_confinement:
        try:
            resolved.relative_to(root_norm)
        except ValueError as exc:
            raise ValueError(
                f"Mapped path '{resolved.as_posix()}' escapes configured {library_type} root '{root_norm.as_posix()}'"
            ) from exc

    return resolved


def _extract_language_name(obj: Any) -> Optional[str]:
    if isinstance(obj, dict):
        name = obj.get("name") or obj.get("isoCode") or obj.get("code")
        return str(name).strip() if name else None
    if isinstance(obj, str) and obj.strip():
        return obj.strip()
    return None


def _http_get_arr_json(
    url: str,
    api_key: str,
    *,
    timeout: float = 10.0,
    http_client: Any = None,
) -> Any:
    headers = {
        "X-Api-Key": api_key,
        "Accept": "application/json",
    }
    if http_client is not None:
        resp = http_client.get(url, headers=headers)
        if int(resp.status_code) >= 400:
            raise RuntimeError(f"HTTP {resp.status_code} from {url}")
        return resp.json()

    if httpx is not None:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(url, headers=headers)
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code} from {url}")
            return resp.json()

    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return json.loads(body.decode("utf-8")) if body else []
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code} from {url}") from exc


def _http_post_arr_json(
    url: str,
    api_key: str,
    payload: dict[str, Any],
    *,
    timeout: float = 10.0,
    http_client: Any = None,
) -> Any:
    headers = {
        "X-Api-Key": api_key,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if http_client is not None:
        resp = http_client.post(url, headers=headers, json=payload)
        if int(resp.status_code) >= 400:
            raise RuntimeError(f"HTTP {resp.status_code} from {url}")
        try:
            return resp.json()
        except Exception:
            return {}

    if httpx is not None:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(url, headers=headers, json=payload)
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code} from {url}")
            try:
                return resp.json()
            except Exception:
                return {}

    encoded = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=encoded, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return json.loads(body.decode("utf-8")) if body else {}
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code} from {url}") from exc


def trigger_radarr_rescan(
    radarr_movie_id: Optional[int],
    *,
    settings: Optional[RuntimeSettings] = None,
    http_client: Any = None,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """
    Post `RescanMovie` to Radarr v3 command API after a video swap or rollback so Radarr
    updates MediaInfo cleanly without re-triggering import loops.
    """
    if not radarr_movie_id:
        return {"ok": False, "skipped": True, "service": "radarr", "reason": "No radarr_movie_id linked"}
    cfg = settings or get_settings()
    if not cfg.radarr_url or not cfg.radarr_api_key:
        return {"ok": False, "skipped": True, "service": "radarr", "reason": "Radarr not configured"}
    try:
        base = _validate_http_url(cfg.radarr_url, "Radarr")
        cmd_payload = {"name": "RescanMovie", "movieId": int(radarr_movie_id)}
        resp = _http_post_arr_json(
            f"{base}/api/v3/command",
            cfg.radarr_api_key,
            cmd_payload,
            timeout=timeout,
            http_client=http_client,
        )
        return {
            "ok": True,
            "skipped": False,
            "service": "radarr",
            "command": "RescanMovie",
            "movie_id": int(radarr_movie_id),
            "command_id": resp.get("id") if isinstance(resp, dict) else None,
        }
    except Exception as exc:
        return {
            "ok": False,
            "skipped": False,
            "service": "radarr",
            "command": "RescanMovie",
            "movie_id": int(radarr_movie_id),
            "error": str(exc),
        }


def trigger_sonarr_rescan(
    sonarr_series_id: Optional[int],
    *,
    settings: Optional[RuntimeSettings] = None,
    http_client: Any = None,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """
    Post `RescanSeries` to Sonarr v3 command API after a video swap or rollback so Sonarr
    updates MediaInfo cleanly without re-triggering import loops.
    """
    if not sonarr_series_id:
        return {"ok": False, "skipped": True, "service": "sonarr", "reason": "No sonarr_series_id linked"}
    cfg = settings or get_settings()
    if not cfg.sonarr_url or not cfg.sonarr_api_key:
        return {"ok": False, "skipped": True, "service": "sonarr", "reason": "Sonarr not configured"}
    try:
        base = _validate_http_url(cfg.sonarr_url, "Sonarr")
        cmd_payload = {"name": "RescanSeries", "seriesId": int(sonarr_series_id)}
        resp = _http_post_arr_json(
            f"{base}/api/v3/command",
            cfg.sonarr_api_key,
            cmd_payload,
            timeout=timeout,
            http_client=http_client,
        )
        return {
            "ok": True,
            "skipped": False,
            "service": "sonarr",
            "command": "RescanSeries",
            "series_id": int(sonarr_series_id),
            "command_id": resp.get("id") if isinstance(resp, dict) else None,
        }
    except Exception as exc:
        return {
            "ok": False,
            "skipped": False,
            "service": "sonarr",
            "command": "RescanSeries",
            "series_id": int(sonarr_series_id),
            "error": str(exc),
        }


def _check_post_swap_loop_guard(
    db_path: Path,
    mapped_path: Path,
) -> Optional[dict[str, Any]]:
    """
    Detect whether an incoming webhook for `mapped_path` corresponds to a file Media Medic
    just swapped/rolled back (unchanged `last_swapped_mtime_ns`). Returns matching row info
    if the event should be suppressed to prevent an infinite rescan/import loop.
    """
    candidates = [mapped_path.as_posix()]
    if mapped_path.exists():
        try:
            resolved_posix = mapped_path.resolve().as_posix()
            if resolved_posix not in candidates:
                candidates.append(resolved_posix)
        except OSError:
            pass
    try:
        current_mtime_ns = int(mapped_path.stat().st_mtime_ns) if mapped_path.is_file() else None
    except OSError:
        current_mtime_ns = None

    with db_session(db_path) as conn:
        for cand in candidates:
            row = conn.execute(
                """
                SELECT id, title, file_path, origin_lang, origin_confidence,
                       is_foreign_film, roku_status, last_swapped_mtime_ns, last_swapped_at
                FROM video_files
                WHERE file_path = ? OR path = ?
                LIMIT 1
                """,
                (cand, cand),
            ).fetchone()
            if row is not None:
                swapped_mtime = row["last_swapped_mtime_ns"]
                if swapped_mtime is not None and current_mtime_ns is not None:
                    # Match within 2 seconds (covers NTFS/WSL2 timestamp quantization)
                    if abs(int(current_mtime_ns) - int(swapped_mtime)) <= 2_000_000_000:
                        return dict(row)
                break
    return None


def _record_webhook_event(
    *,
    db_path: Path,
    source: str,
    event_type: str,
    title: Optional[str],
    file_path: Optional[str],
    origin_lang: Optional[str],
    action_taken: str,
    payload: dict[str, Any],
    video_file_id: Optional[int] = None,
    status: str = "processed",
    error_message: Optional[str] = None,
) -> int:
    now_iso = _utc_now_iso()
    with db_write_session(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO arr_webhook_events (
                source, event_type, title, file_path, origin_lang,
                action_taken, payload_json, video_file_id, status,
                error_message, received_at, processed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source,
                event_type,
                title,
                file_path,
                origin_lang,
                action_taken,
                json.dumps(payload),
                video_file_id,
                status,
                error_message,
                now_iso,
                now_iso,
            ),
        )
        return int(cur.lastrowid)


def _maybe_enqueue_auto_remux(
    *,
    db_path: Path,
    video_id: int,
    plan: dict[str, Any],
    settings: RuntimeSettings,
) -> Optional[int]:
    """
    Strictly enforce Pass 4 Section 1.1 auto-remux safety guard:
      - ARR_AUTO_REMUX_ON_IMPORT == True
      - roku_status == "REMUX_AUDIO_ONLY" (NEVER auto-transcodes video!)
      - origin_confidence >= 0.95 (NEVER touches low-confidence files!)
    """
    origin = plan.get("origin") or {}
    confidence = float(origin.get("origin_confidence") or 0.0)
    roku_status = str(plan.get("roku_status") or "")
    review_required = bool(origin.get("review_required"))

    if (
        not settings.arr_auto_remux_on_import
        or roku_status != "REMUX_AUDIO_ONLY"
        or confidence < 0.95
        or review_required
    ):
        return None

    now_iso = _utc_now_iso()
    with db_write_session(db_path) as conn:
        existing_job = conn.execute(
            """
            SELECT id FROM video_jobs
            WHERE video_file_id = ? AND status IN ('queued', 'running')
            ORDER BY id DESC LIMIT 1
            """,
            (video_id,),
        ).fetchone()
        if existing_job is not None:
            return int(existing_job["id"])

        cur = conn.execute(
            """
            INSERT INTO video_jobs (
                video_file_id, job_type, status, plan_json, ffmpeg_cmd_json,
                progress_pct, created_at
            ) VALUES (?, 'remux_audio', 'queued', ?, '[]', 0.0, ?)
            """,
            (video_id, json.dumps(plan), now_iso),
        )
        return int(cur.lastrowid)


def handle_radarr_webhook(
    payload: dict[str, Any],
    *,
    db_path: Optional[Path] = None,
    settings: Optional[RuntimeSettings] = None,
    probe_fn: Optional[ProbeFn] = None,
    probe_payload: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Handle Radarr Test, Download (Import/Upgrade), and Rename webhooks."""
    cfg = settings or get_settings()
    target_db = db_path or get_db_path()
    init_db(target_db)

    event_type = str(payload.get("eventType") or "").strip() or "Unknown"
    event_lower = event_type.lower()
    movie = payload.get("movie") if isinstance(payload.get("movie"), dict) else {}
    movie_file = payload.get("movieFile") if isinstance(payload.get("movieFile"), dict) else {}

    title = str(movie.get("title") or "").strip() or None
    year = movie.get("year")
    orig_lang_raw = _extract_language_name(movie.get("originalLanguage"))
    orig_lang_iso = normalize_language_code(orig_lang_raw) if orig_lang_raw else None

    if event_lower == "test":
        event_id = _record_webhook_event(
            db_path=target_db,
            source="radarr",
            event_type="Test",
            title=title or "Radarr Connection Test",
            file_path=None,
            origin_lang=orig_lang_iso,
            action_taken="test_ok",
            payload=payload,
        )
        return {
            "ok": True,
            "source": "radarr",
            "event_type": "Test",
            "event_id": event_id,
            "action_taken": "test_ok",
            "message": "Radarr webhook test received cleanly.",
        }

    if event_lower == "rename":
        event_id = _record_webhook_event(
            db_path=target_db,
            source="radarr",
            event_type=event_type,
            title=title,
            file_path=str(movie_file.get("path") or "") or None,
            origin_lang=orig_lang_iso,
            action_taken="ignored_rename_loop_guard",
            payload=payload,
        )
        return {
            "ok": True,
            "source": "radarr",
            "event_type": event_type,
            "event_id": event_id,
            "auto_remux_job_id": None,
            "loop_suppressed": True,
            "action_taken": "ignored_rename_loop_guard",
            "message": "Radarr Rename event ignored to prevent post-swap webhook loops.",
        }

    if event_lower != "download":
        event_id = _record_webhook_event(
            db_path=target_db,
            source="radarr",
            event_type=event_type,
            title=title,
            file_path=None,
            origin_lang=orig_lang_iso,
            action_taken="ignored_event",
            payload=payload,
        )
        return {
            "ok": True,
            "source": "radarr",
            "event_type": event_type,
            "event_id": event_id,
            "action_taken": "ignored_event",
            "message": f"Radarr event '{event_type}' logged (no action required).",
        }

    raw_file_path = str(movie_file.get("path") or "").strip()
    if not raw_file_path and movie.get("folderPath") and movie_file.get("relativePath"):
        raw_file_path = f"{str(movie['folderPath']).rstrip('/')}/{str(movie_file['relativePath']).lstrip('/')}"

    if not raw_file_path:
        event_id = _record_webhook_event(
            db_path=target_db,
            source="radarr",
            event_type=event_type,
            title=title,
            file_path=None,
            origin_lang=orig_lang_iso,
            action_taken="missing_file_path",
            payload=payload,
            status="error",
            error_message="Radarr payload missing movieFile.path",
        )
        raise ValueError("Radarr Download/Rename payload must include movieFile.path")

    mapped_path = map_arr_path(raw_file_path, library_type="movie", settings=cfg)

    swapped_row = _check_post_swap_loop_guard(target_db, mapped_path)
    if swapped_row is not None:
        event_id = _record_webhook_event(
            db_path=target_db,
            source="radarr",
            event_type=event_type,
            title=swapped_row.get("title") or title,
            file_path=swapped_row.get("file_path") or mapped_path.as_posix(),
            origin_lang=swapped_row.get("origin_lang") or orig_lang_iso,
            action_taken="ignored_post_swap_mtime",
            payload=payload,
            video_file_id=int(swapped_row["id"]),
        )
        return {
            "ok": True,
            "source": "radarr",
            "event_type": event_type,
            "event_id": event_id,
            "video_file_id": int(swapped_row["id"]),
            "file_path": swapped_row.get("file_path") or mapped_path.as_posix(),
            "origin_lang": swapped_row.get("origin_lang"),
            "origin_confidence": float(swapped_row.get("origin_confidence") or 0.0),
            "is_foreign_film": bool(swapped_row.get("is_foreign_film")),
            "roku_status": swapped_row.get("roku_status"),
            "auto_remux_job_id": None,
            "loop_suppressed": True,
            "action_taken": "ignored_post_swap_mtime",
        }

    arr_meta = {
        "radarr_movie_id": movie.get("id"),
        "tmdb_id": movie.get("tmdbId"),
        "title": title,
        "year": year,
        "arr_original_language": orig_lang_raw,
        "arr_original_title": movie.get("originalTitle"),
        "arr_source": "radarr",
    }

    inspected = inspect_and_upsert_video_file(
        mapped_path,
        library_type="movie",
        library_root=cfg.movies_root,
        db_path=target_db,
        settings=cfg,
        arr_metadata=arr_meta,
        probe_fn=probe_fn,
        probe_payload=probe_payload,
        force_reprobe=True,
    )
    video = inspected["video"]
    plan = inspected["plan"]

    auto_job_id = _maybe_enqueue_auto_remux(
        db_path=target_db,
        video_id=int(video["id"]),
        plan=plan,
        settings=cfg,
    )
    action_taken = (
        f"probed_and_enqueued_job:{auto_job_id}"
        if auto_job_id is not None
        else f"probed:{video['roku_status']}"
    )

    event_id = _record_webhook_event(
        db_path=target_db,
        source="radarr",
        event_type=event_type,
        title=video["title"],
        file_path=video["file_path"],
        origin_lang=video["origin_lang"],
        action_taken=action_taken,
        payload=payload,
        video_file_id=int(video["id"]),
    )

    return {
        "ok": True,
        "source": "radarr",
        "event_type": event_type,
        "event_id": event_id,
        "video_file_id": int(video["id"]),
        "file_path": video["file_path"],
        "origin_lang": video["origin_lang"],
        "origin_confidence": video["origin_confidence"],
        "is_foreign_film": video["is_foreign_film"],
        "roku_status": video["roku_status"],
        "auto_remux_job_id": auto_job_id,
        "action_taken": action_taken,
        "video": video,
        "plan": plan,
    }


def handle_sonarr_webhook(
    payload: dict[str, Any],
    *,
    db_path: Optional[Path] = None,
    settings: Optional[RuntimeSettings] = None,
    probe_fn: Optional[ProbeFn] = None,
    probe_payload: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Handle Sonarr Test, Download (Import/Upgrade), and Rename webhooks."""
    cfg = settings or get_settings()
    target_db = db_path or get_db_path()
    init_db(target_db)

    event_type = str(payload.get("eventType") or "").strip() or "Unknown"
    event_lower = event_type.lower()
    series = payload.get("series") if isinstance(payload.get("series"), dict) else {}
    episodes = payload.get("episodes") if isinstance(payload.get("episodes"), list) else []
    episode_file = payload.get("episodeFile") if isinstance(payload.get("episodeFile"), dict) else {}
    renamed_files = (
        payload.get("renamedEpisodeFiles")
        if isinstance(payload.get("renamedEpisodeFiles"), list)
        else []
    )

    series_title = str(series.get("title") or "").strip() or None
    orig_lang_raw = _extract_language_name(series.get("originalLanguage"))
    orig_lang_iso = normalize_language_code(orig_lang_raw) if orig_lang_raw else None

    if event_lower == "test":
        event_id = _record_webhook_event(
            db_path=target_db,
            source="sonarr",
            event_type="Test",
            title=series_title or "Sonarr Connection Test",
            file_path=None,
            origin_lang=orig_lang_iso,
            action_taken="test_ok",
            payload=payload,
        )
        return {
            "ok": True,
            "source": "sonarr",
            "event_type": "Test",
            "event_id": event_id,
            "action_taken": "test_ok",
            "message": "Sonarr webhook test received cleanly.",
        }

    if event_lower == "rename":
        event_id = _record_webhook_event(
            db_path=target_db,
            source="sonarr",
            event_type=event_type,
            title=series_title,
            file_path=str(episode_file.get("path") or "") or None,
            origin_lang=orig_lang_iso,
            action_taken="ignored_rename_loop_guard",
            payload=payload,
        )
        return {
            "ok": True,
            "source": "sonarr",
            "event_type": event_type,
            "event_id": event_id,
            "auto_remux_job_id": None,
            "loop_suppressed": True,
            "action_taken": "ignored_rename_loop_guard",
            "message": "Sonarr Rename event ignored to prevent post-swap webhook loops.",
        }

    if event_lower != "download":
        event_id = _record_webhook_event(
            db_path=target_db,
            source="sonarr",
            event_type=event_type,
            title=series_title,
            file_path=None,
            origin_lang=orig_lang_iso,
            action_taken="ignored_event",
            payload=payload,
        )
        return {
            "ok": True,
            "source": "sonarr",
            "event_type": event_type,
            "event_id": event_id,
            "action_taken": "ignored_event",
            "message": f"Sonarr event '{event_type}' logged (no action required).",
        }

    # Build episode display title if episode details are present
    ep_suffix = ""
    if episodes and isinstance(episodes[0], dict):
        ep0 = episodes[0]
        s_num = ep0.get("seasonNumber")
        e_num = ep0.get("episodeNumber")
        e_title = ep0.get("title")
        if s_num is not None and e_num is not None:
            ep_suffix = f" - S{int(s_num):02d}E{int(e_num):02d}"
            if e_title:
                ep_suffix += f" - {e_title}"

    file_entries: list[dict[str, Any]] = []
    if episode_file.get("path") or (series.get("path") and episode_file.get("relativePath")):
        file_entries.append(episode_file)
    for rf in renamed_files:
        if isinstance(rf, dict) and (rf.get("path") or rf.get("relativePath")):
            file_entries.append(rf)

    if not file_entries:
        _record_webhook_event(
            db_path=target_db,
            source="sonarr",
            event_type=event_type,
            title=series_title,
            file_path=None,
            origin_lang=orig_lang_iso,
            action_taken="missing_file_path",
            payload=payload,
            status="error",
            error_message="Sonarr payload missing episodeFile.path",
        )
        raise ValueError("Sonarr Download/Rename payload must include episodeFile.path")

    results: list[dict[str, Any]] = []
    last_event_id: Optional[int] = None

    for ef in file_entries:
        raw_path = str(ef.get("path") or "").strip()
        if not raw_path and series.get("path") and ef.get("relativePath"):
            raw_path = f"{str(series['path']).rstrip('/')}/{str(ef['relativePath']).lstrip('/')}"
        mapped_path = map_arr_path(raw_path, library_type="tv", settings=cfg)

        swapped_row = _check_post_swap_loop_guard(target_db, mapped_path)
        if swapped_row is not None:
            last_event_id = _record_webhook_event(
                db_path=target_db,
                source="sonarr",
                event_type=event_type,
                title=swapped_row.get("title") or series_title,
                file_path=swapped_row.get("file_path") or mapped_path.as_posix(),
                origin_lang=swapped_row.get("origin_lang") or orig_lang_iso,
                action_taken="ignored_post_swap_mtime",
                payload=payload,
                video_file_id=int(swapped_row["id"]),
            )
            results.append(
                {
                    "video_file_id": int(swapped_row["id"]),
                    "file_path": swapped_row.get("file_path") or mapped_path.as_posix(),
                    "origin_lang": swapped_row.get("origin_lang"),
                    "origin_confidence": float(swapped_row.get("origin_confidence") or 0.0),
                    "is_foreign_film": bool(swapped_row.get("is_foreign_film")),
                    "roku_status": swapped_row.get("roku_status"),
                    "auto_remux_job_id": None,
                    "loop_suppressed": True,
                    "action_taken": "ignored_post_swap_mtime",
                }
            )
            continue

        display_title = f"{series_title}{ep_suffix}" if series_title else mapped_path.stem
        arr_meta = {
            "sonarr_series_id": series.get("id"),
            "sonarr_episode_file_id": ef.get("id"),
            "tvdb_id": series.get("tvdbId"),
            "title": display_title,
            "year": series.get("year"),
            "arr_original_language": orig_lang_raw,
            "arr_original_title": series.get("originalTitle") or series_title,
            "arr_source": "sonarr",
        }

        inspected = inspect_and_upsert_video_file(
            mapped_path,
            library_type="tv",
            library_root=cfg.tv_root,
            db_path=target_db,
            settings=cfg,
            arr_metadata=arr_meta,
            probe_fn=probe_fn,
            probe_payload=probe_payload,
            force_reprobe=True,
        )
        video = inspected["video"]
        plan = inspected["plan"]
        auto_job_id = _maybe_enqueue_auto_remux(
            db_path=target_db,
            video_id=int(video["id"]),
            plan=plan,
            settings=cfg,
        )
        action_taken = (
            f"probed_and_enqueued_job:{auto_job_id}"
            if auto_job_id is not None
            else f"probed:{video['roku_status']}"
        )
        last_event_id = _record_webhook_event(
            db_path=target_db,
            source="sonarr",
            event_type=event_type,
            title=video["title"],
            file_path=video["file_path"],
            origin_lang=video["origin_lang"],
            action_taken=action_taken,
            payload=payload,
            video_file_id=int(video["id"]),
        )
        results.append(
            {
                "video_file_id": int(video["id"]),
                "file_path": video["file_path"],
                "origin_lang": video["origin_lang"],
                "origin_confidence": video["origin_confidence"],
                "is_foreign_film": video["is_foreign_film"],
                "roku_status": video["roku_status"],
                "auto_remux_job_id": auto_job_id,
                "action_taken": action_taken,
                "video": video,
                "plan": plan,
            }
        )

    primary = results[0]
    return {
        "ok": True,
        "source": "sonarr",
        "event_type": event_type,
        "event_id": last_event_id,
        "processed_count": len(results),
        **primary,
        "items": results,
    }


def _apply_arr_metadata_to_db(
    *,
    db_path: Path,
    mapped_path: Path,
    library_type: str,
    library_root: Path,
    arr_meta: dict[str, Any],
    settings: RuntimeSettings,
    probe_fn: Optional[ProbeFn] = None,
) -> str:
    """
    Merge Radarr/Sonarr metadata into SQLite video_files.
    - If row already exists: updates Arr fields and re-evaluates origin + Roku status from stored streams.
    - If file exists on disk and not yet in DB: probes & inserts via inspect_and_upsert_video_file.
    - Otherwise: creates/updates metadata-linked row (ready for next scan) with authoritative origin.
    """
    path_str = mapped_path.resolve().as_posix() if mapped_path.exists() else mapped_path.as_posix()
    now_iso = _utc_now_iso()

    with db_session(db_path) as conn:
        existing = conn.execute(
            "SELECT id, last_probed_at FROM video_files WHERE file_path = ? OR path = ? LIMIT 1",
            (path_str, path_str),
        ).fetchone()

    if existing is None and mapped_path.is_file():
        inspect_and_upsert_video_file(
            mapped_path,
            library_type=library_type,
            library_root=library_root,
            db_path=db_path,
            settings=settings,
            arr_metadata=arr_meta,
            probe_fn=probe_fn,
            force_reprobe=False,
        )
        return "probed_and_linked"

    with db_write_session(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM video_files WHERE file_path = ? OR path = ? LIMIT 1",
            (path_str, path_str),
        ).fetchone()

        if row is not None:
            video_id = int(row["id"])
            streams = _load_streams_for_file(conn, video_id)
            audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
            user_override = (
                str(row["origin_lang"])
                if row["origin_source"] == "user_override" and row["origin_lang"]
                else None
            )
            origin = classify_video_origin(
                file_path=mapped_path,
                audio_streams=audio_streams,
                arr_original_language=arr_meta.get("arr_original_language"),
                arr_source=arr_meta.get("arr_source"),
                user_override_lang=user_override,
            )
            plan = evaluate_video_and_build_plan(
                file_path=mapped_path,
                size_bytes=int(row["size_bytes"] or row["file_size"] or 0),
                overall_bitrate=row["overall_bitrate"],
                streams=streams,
                origin=origin,
                settings=settings,
                foreign_default_audio=row["user_default_audio"],
            )
            conn.execute(
                """
                UPDATE video_files
                SET title = COALESCE(?, title),
                    year = COALESCE(?, year),
                    radarr_movie_id = COALESCE(?, radarr_movie_id),
                    sonarr_series_id = COALESCE(?, sonarr_series_id),
                    sonarr_episode_file_id = COALESCE(?, sonarr_episode_file_id),
                    tmdb_id = COALESCE(?, tmdb_id),
                    tvdb_id = COALESCE(?, tvdb_id),
                    arr_original_language = COALESCE(?, arr_original_language),
                    arr_original_title = COALESCE(?, arr_original_title),
                    arr_synced_at = ?,
                    origin_lang = ?,
                    origin_confidence = ?,
                    origin_source = ?,
                    is_foreign_film = ?,
                    review_required = ?,
                    origin_reasons_json = ?,
                    roku_status = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    arr_meta.get("title"),
                    arr_meta.get("year"),
                    arr_meta.get("radarr_movie_id"),
                    arr_meta.get("sonarr_series_id"),
                    arr_meta.get("sonarr_episode_file_id"),
                    arr_meta.get("tmdb_id"),
                    arr_meta.get("tvdb_id"),
                    arr_meta.get("arr_original_language"),
                    arr_meta.get("arr_original_title"),
                    now_iso,
                    origin.origin_lang,
                    origin.origin_confidence,
                    origin.origin_source,
                    1 if origin.is_foreign_film else 0,
                    1 if origin.review_required else 0,
                    json.dumps(list(origin.reasons)),
                    plan["roku_status"],
                    now_iso,
                    video_id,
                ),
            )
            conn.execute("DELETE FROM video_audit_findings WHERE video_file_id = ?", (video_id,))
            for f in plan["findings"]:
                conn.execute(
                    """
                    INSERT INTO video_audit_findings (
                        video_file_id, finding_type, code, severity, summary,
                        recommended_action, details_json, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, '{}', 'open', ?)
                    """,
                    (
                        video_id,
                        f["code"],
                        f["code"],
                        f["severity"],
                        f["summary"],
                        f.get("recommended_action") or "",
                        now_iso,
                    ),
                )
            return "updated_existing"

        # File not yet scanned / mounted on disk: persist authoritative Arr metadata entry
        origin = classify_video_origin(
            file_path=mapped_path,
            audio_streams=[],
            arr_original_language=arr_meta.get("arr_original_language"),
            arr_source=arr_meta.get("arr_source"),
        )
        try:
            rel_path = mapped_path.relative_to(library_root).as_posix()
        except ValueError:
            rel_path = mapped_path.name

        conn.execute(
            """
            INSERT INTO video_files (
                library_type, path, file_path, rel_path, title, year,
                file_size, size_bytes, mtime_ns, container, roku_status,
                origin_lang, origin_confidence, origin_source,
                is_foreign_film, review_required, origin_reasons_json,
                radarr_movie_id, sonarr_series_id, sonarr_episode_file_id,
                tmdb_id, tvdb_id, arr_original_language, arr_original_title,
                arr_synced_at, updated_at
            ) VALUES (
                ?, ?, ?, ?, ?, ?,
                0, 0, 0, ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?
            )
            """,
            (
                library_type,
                path_str,
                path_str,
                rel_path,
                arr_meta.get("title") or mapped_path.stem,
                arr_meta.get("year"),
                mapped_path.suffix.lstrip(".").lower() or "mkv",
                "REVIEW_REQUIRED" if origin.review_required else "DIRECT_PLAY_READY",
                origin.origin_lang,
                origin.origin_confidence,
                origin.origin_source,
                1 if origin.is_foreign_film else 0,
                1 if origin.review_required else 0,
                json.dumps(list(origin.reasons)),
                arr_meta.get("radarr_movie_id"),
                arr_meta.get("sonarr_series_id"),
                arr_meta.get("sonarr_episode_file_id"),
                arr_meta.get("tmdb_id"),
                arr_meta.get("tvdb_id"),
                arr_meta.get("arr_original_language"),
                arr_meta.get("arr_original_title"),
                now_iso,
                now_iso,
            ),
        )
        return "indexed_metadata_only"


def sync_arr_libraries(
    *,
    db_path: Optional[Path] = None,
    settings: Optional[RuntimeSettings] = None,
    http_client: Any = None,
    probe_fn: Optional[ProbeFn] = None,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """
    Full-Library Local API Sync (`POST /api/arr/sync`):
      - Radarr: GET {RADARR_URL}/api/v3/movie
      - Sonarr: GET {SONARR_URL}/api/v3/series + GET {SONARR_URL}/api/v3/episodefile?seriesId={id}
    """
    cfg = settings or get_settings()
    target_db = db_path or get_db_path()
    init_db(target_db)

    now_iso = _utc_now_iso()
    radarr_summary: dict[str, Any] = {
        "configured": bool(cfg.radarr_url and cfg.radarr_api_key),
        "reachable": False,
        "synced_movies": 0,
        "skipped": 0,
        "error": None,
    }
    sonarr_summary: dict[str, Any] = {
        "configured": bool(cfg.sonarr_url and cfg.sonarr_api_key),
        "reachable": False,
        "synced_series": 0,
        "synced_episodes": 0,
        "skipped": 0,
        "error": None,
    }

    # --- Radarr Sync ---
    if radarr_summary["configured"]:
        try:
            base = _validate_http_url(cfg.radarr_url, "Radarr")
            movies = _http_get_arr_json(
                f"{base}/api/v3/movie",
                cfg.radarr_api_key,
                timeout=timeout,
                http_client=http_client,
            )
            radarr_summary["reachable"] = True
            if isinstance(movies, list):
                for m in movies:
                    if not isinstance(m, dict):
                        continue
                    mf = m.get("movieFile")
                    if not isinstance(mf, dict) or not mf.get("path"):
                        radarr_summary["skipped"] += 1
                        continue
                    try:
                        mapped = map_arr_path(str(mf["path"]), library_type="movie", settings=cfg)
                    except ValueError:
                        radarr_summary["skipped"] += 1
                        continue
                    orig_lang = _extract_language_name(m.get("originalLanguage"))
                    _apply_arr_metadata_to_db(
                        db_path=target_db,
                        mapped_path=mapped,
                        library_type="movie",
                        library_root=cfg.movies_root,
                        arr_meta={
                            "radarr_movie_id": m.get("id"),
                            "tmdb_id": m.get("tmdbId"),
                            "title": m.get("title"),
                            "year": m.get("year"),
                            "arr_original_language": orig_lang,
                            "arr_original_title": m.get("originalTitle"),
                            "arr_source": "radarr",
                        },
                        settings=cfg,
                        probe_fn=probe_fn,
                    )
                    radarr_summary["synced_movies"] += 1
        except Exception as exc:
            radarr_summary["error"] = str(exc)

    # --- Sonarr Sync ---
    if sonarr_summary["configured"]:
        try:
            base = _validate_http_url(cfg.sonarr_url, "Sonarr")
            series_list = _http_get_arr_json(
                f"{base}/api/v3/series",
                cfg.sonarr_api_key,
                timeout=timeout,
                http_client=http_client,
            )
            sonarr_summary["reachable"] = True
            if isinstance(series_list, list):
                for s in series_list:
                    if not isinstance(s, dict) or s.get("id") is None:
                        continue
                    sid = int(s["id"])
                    orig_lang = _extract_language_name(s.get("originalLanguage"))
                    ep_files = _http_get_arr_json(
                        f"{base}/api/v3/episodefile?seriesId={sid}",
                        cfg.sonarr_api_key,
                        timeout=timeout,
                        http_client=http_client,
                    )
                    sonarr_summary["synced_series"] += 1
                    if not isinstance(ep_files, list):
                        continue
                    for ef in ep_files:
                        if not isinstance(ef, dict) or not ef.get("path"):
                            sonarr_summary["skipped"] += 1
                            continue
                        try:
                            mapped = map_arr_path(str(ef["path"]), library_type="tv", settings=cfg)
                        except ValueError:
                            sonarr_summary["skipped"] += 1
                            continue
                        ep_title = f"{s.get('title') or 'Series'} - {mapped.stem}"
                        _apply_arr_metadata_to_db(
                            db_path=target_db,
                            mapped_path=mapped,
                            library_type="tv",
                            library_root=cfg.tv_root,
                            arr_meta={
                                "sonarr_series_id": sid,
                                "sonarr_episode_file_id": ef.get("id"),
                                "tvdb_id": s.get("tvdbId"),
                                "title": ep_title,
                                "year": s.get("year"),
                                "arr_original_language": orig_lang,
                                "arr_original_title": s.get("originalTitle") or s.get("title"),
                                "arr_source": "sonarr",
                            },
                            settings=cfg,
                            probe_fn=probe_fn,
                        )
                        sonarr_summary["synced_episodes"] += 1
        except Exception as exc:
            sonarr_summary["error"] = str(exc)

    # Update sync_state reachability & timestamps
    with db_write_session(target_db) as conn:
        conn.execute(
            """
            UPDATE sync_state
            SET radarr_reachable = ?,
                radarr_last_sync_at = CASE WHEN ? = 1 THEN ? ELSE radarr_last_sync_at END,
                sonarr_reachable = ?,
                sonarr_last_sync_at = CASE WHEN ? = 1 THEN ? ELSE sonarr_last_sync_at END,
                updated_at = ?
            WHERE key = 'global'
            """,
            (
                1 if radarr_summary["reachable"] else 0,
                1 if radarr_summary["reachable"] else 0,
                now_iso,
                1 if sonarr_summary["reachable"] else 0,
                1 if sonarr_summary["reachable"] else 0,
                now_iso,
                now_iso,
            ),
        )

    return {
        "status": "completed",
        "synced_at": now_iso,
        "radarr": radarr_summary,
        "sonarr": sonarr_summary,
    }


def list_arr_events(
    *,
    source: Optional[str] = None,
    limit: int = 50,
    db_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Return recent Radarr/Sonarr webhook intake events ordered newest-first."""
    target_db = db_path or get_db_path()
    init_db(target_db)

    clauses: list[str] = []
    params: list[Any] = []
    if source and source.lower() in {"radarr", "sonarr"}:
        clauses.append("source = ?")
        params.append(source.lower())

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with db_session(target_db) as conn:
        total = int(
            conn.execute(f"SELECT COUNT(*) FROM arr_webhook_events {where_sql}", params).fetchone()[0]
        )
        rows = conn.execute(
            f"""
            SELECT id, source, event_type, title, file_path, origin_lang,
                   action_taken, video_file_id, status, error_message,
                   received_at, processed_at
            FROM arr_webhook_events
            {where_sql}
            ORDER BY id DESC
            LIMIT ?
            """,
            [*params, limit],
        ).fetchall()

    items = [
        {
            "id": int(r["id"]),
            "source": str(r["source"]),
            "event_type": str(r["event_type"]),
            "title": r["title"],
            "file_path": r["file_path"],
            "origin_lang": r["origin_lang"],
            "action_taken": r["action_taken"],
            "video_file_id": r["video_file_id"],
            "status": str(r["status"]),
            "error_message": r["error_message"],
            "received_at": str(r["received_at"]),
            "processed_at": r["processed_at"],
        }
        for r in rows
    ]
    return {"items": items, "total": total}
