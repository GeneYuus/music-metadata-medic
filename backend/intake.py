from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .arr_client import sync_arr_libraries
from .config import RuntimeSettings, get_settings
from .db import db_session, db_write_session, get_db_path, init_db
from .music_writer import (
    _is_format_mismatch,
    detect_magic_container,
    is_appledouble_path,
    read_audio_tags_snapshot,
    write_audio_tags,
)
from .sync import async_trigger_jellyfin_refresh
from .video_auditor import get_video_plan, inspect_and_upsert_video_file

router = APIRouter(prefix="/api/intake", tags=["intake"])

UPLOAD_CHUNK_BYTES = 1024 * 1024  # 1 MB streaming chunks — never buffer large files in RAM
INTAKE_VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mkv", ".mp4", ".mov", ".avi", ".ts", ".m4v"})
INTAKE_AUDIO_EXTENSIONS: frozenset[str] = frozenset(
    {".flac", ".mp3", ".m4a", ".dsf", ".wav", ".ogg", ".opus"}
)

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._()\-\s]+")
_SAFE_SUBPATH_SEGMENT_RE = re.compile(r"[^A-Za-z0-9._()\-\s]+")
_CAT_DATE_AA_RE = re.compile(r"(?:\b[A-Z]{2,6}[-_]?\d{3,6}\b|\b(?:19|20)\d{2}\b)")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sanitize_filename(raw_name: str | None) -> str:
    base = Path(str(raw_name or "media_upload")).name
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip(" .")
    if not cleaned:
        cleaned = "media_upload"
    if len(cleaned) > 180:
        stem = Path(cleaned).stem[:160]
        ext = Path(cleaned).suffix[:16]
        cleaned = f"{stem}{ext}"
    return cleaned


def _allowed_roots(settings: RuntimeSettings) -> list[tuple[str, Path]]:
    return [
        ("music", settings.music_root),
        ("movies", settings.movies_root),
        ("tv", settings.tv_root),
        ("staging", settings.staging_root),
    ]


def _resolve_within_allowed_roots(
    raw_path: str,
    settings: RuntimeSettings,
) -> tuple[Path, str]:
    """
    Resolve a user-supplied server path and verify strict confinement inside
    configured media/staging roots (/media/music, /media/movies, /media/tv, /staging).
    """
    cleaned = str(raw_path or "").strip()
    if not cleaned:
        raise ValueError("Server path is required")
    candidate = Path(cleaned).resolve()
    for root_name, root_dir in _allowed_roots(settings):
        try:
            resolved_root = root_dir.resolve()
            candidate.relative_to(resolved_root)
            return candidate, root_name
        except (ValueError, OSError):
            continue
    raise PermissionError(
        "Path must reside within configured /media/music, /media/movies, /media/tv, or /staging roots"
    )


def _resolve_within_staging_intake(
    candidate: Path,
    settings: RuntimeSettings,
) -> Path:
    intake_base = (settings.staging_root / "intake").resolve()
    resolved = candidate.resolve()
    try:
        resolved.relative_to(intake_base)
    except ValueError as exc:
        raise PermissionError("Intake file path is outside staging intake directory") from exc
    return resolved


def _sanitize_relative_subpath(raw_subpath: str | None) -> Path:
    if not raw_subpath or not raw_subpath.strip():
        return Path(".")
    parts: list[str] = []
    for raw_part in str(raw_subpath).replace("\\", "/").split("/"):
        part = raw_part.strip()
        if not part or part in {".", ".."}:
            continue
        safe = _SAFE_SUBPATH_SEGMENT_RE.sub("_", part).strip(" .")
        if safe:
            parts.append(safe[:120])
    return Path(*parts) if parts else Path(".")


def _inspect_audio_file(file_path: Path) -> dict[str, Any]:
    ext = file_path.suffix.lower()
    detected = detect_magic_container(file_path)
    mismatch = _is_format_mismatch(ext, detected)
    snapshot = read_audio_tags_snapshot(file_path)

    tags = {
        "artist": snapshot.get("artist") or "",
        "album_artist": snapshot.get("album_artist") or "",
        "album": snapshot.get("album") or "",
        "title": snapshot.get("title") or file_path.stem,
        "year": snapshot.get("year"),
        "disc_no": snapshot.get("disc_no"),
        "disc_total": snapshot.get("disc_total"),
        "track_no": snapshot.get("track_no"),
        "track_total": snapshot.get("track_total"),
    }

    anomalies: list[dict[str, Any]] = []
    if is_appledouble_path(file_path):
        anomalies.append(
            {
                "code": "APPLEDOUBLE_OR_CORRUPT",
                "severity": "HIGH",
                "summary": "AppleDouble metadata sidecar file detected.",
            }
        )
    if mismatch:
        anomalies.append(
            {
                "code": "FORMAT_MISMATCH",
                "severity": "HIGH",
                "summary": f"Container magic ({detected or 'unknown'}) does not match {ext} extension.",
            }
        )
    if not tags["album_artist"] and tags["artist"]:
        anomalies.append(
            {
                "code": "SINGLE_ARTIST_AA_MISMATCH",
                "severity": "MEDIUM",
                "summary": "Album Artist is empty; Jellyfin and Control4 may split this album.",
            }
        )
    elif tags["album_artist"] and _CAT_DATE_AA_RE.search(str(tags["album_artist"])):
        anomalies.append(
            {
                "code": "CATALOG_OR_DATE_IN_AA",
                "severity": "MEDIUM",
                "summary": "Catalog number or release date detected inside Album Artist.",
            }
        )
    if snapshot.get("mb_ids"):
        anomalies.append(
            {
                "code": "STALE_MUSICBRAINZ_IDS",
                "severity": "LOW",
                "summary": "Embedded MusicBrainz release IDs present; strip when editing Album/Album Artist.",
            }
        )

    return {
        "format_detected": detected or ext.lstrip("."),
        "format_mismatch": mismatch,
        "tags": tags,
        "anomalies": anomalies,
        "has_mb_ids": bool(snapshot.get("mb_ids")),
    }


def _persist_intake_item(
    *,
    intake_id: str,
    kind: Literal["video", "audio"],
    source: str,
    filename: str,
    source_path: Path,
    size_bytes: int,
    extension: str,
    format_detected: Optional[str] = None,
    video_file_id: Optional[int] = None,
    status: str = "inspected",
    tags: Optional[dict[str, Any]] = None,
    anomalies: Optional[list[dict[str, Any]]] = None,
    db_path: Optional[Path] = None,
) -> dict[str, Any]:
    target_db = db_path or get_db_path()
    init_db(target_db)
    now = _utc_now_iso()
    with db_write_session(target_db) as conn:
        conn.execute(
            """
            INSERT INTO intake_items (
                intake_id, kind, source, filename, source_path, output_path,
                size_bytes, extension, format_detected, video_file_id, status,
                tags_json, anomalies_json, committed_library, committed_path,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)
            ON CONFLICT(intake_id) DO UPDATE SET
                status = excluded.status,
                output_path = excluded.output_path,
                tags_json = excluded.tags_json,
                anomalies_json = excluded.anomalies_json,
                updated_at = excluded.updated_at
            """,
            (
                intake_id,
                kind,
                source,
                filename,
                source_path.as_posix(),
                source_path.as_posix(),
                size_bytes,
                extension,
                format_detected,
                video_file_id,
                status,
                json.dumps(tags or {}),
                json.dumps(anomalies or []),
                now,
                now,
            ),
        )
        if video_file_id is not None and source == "intake":
            conn.execute(
                "UPDATE video_files SET source = 'intake', updated_at = ? WHERE id = ?",
                (now, video_file_id),
            )
    return {
        "intake_id": intake_id,
        "kind": kind,
        "source": source,
        "filename": filename,
        "source_path": source_path.as_posix(),
        "output_path": source_path.as_posix(),
        "size_bytes": size_bytes,
        "extension": extension,
        "format_detected": format_detected,
        "video_file_id": video_file_id,
        "status": status,
        "tags": tags or {},
        "anomalies": anomalies or [],
        "committed_library": None,
        "committed_path": None,
        "created_at": now,
        "updated_at": now,
    }


def _row_to_intake(row: Any) -> dict[str, Any]:
    try:
        tags = json.loads(row["tags_json"] or "{}")
    except (json.JSONDecodeError, TypeError):
        tags = {}
    try:
        anomalies = json.loads(row["anomalies_json"] or "[]")
    except (json.JSONDecodeError, TypeError):
        anomalies = []
    return {
        "intake_id": row["intake_id"],
        "kind": row["kind"],
        "source": row["source"],
        "filename": row["filename"],
        "source_path": row["source_path"],
        "output_path": row["output_path"] or row["source_path"],
        "size_bytes": int(row["size_bytes"] or 0),
        "extension": row["extension"],
        "format_detected": row["format_detected"],
        "video_file_id": row["video_file_id"],
        "status": row["status"],
        "tags": tags,
        "anomalies": anomalies,
        "committed_library": row["committed_library"],
        "committed_path": row["committed_path"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


class IntakePathRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=2048)


class IntakeAudioApplyRequest(BaseModel):
    album_artist: Optional[str] = None
    artist: Optional[str] = None
    album: Optional[str] = None
    title: Optional[str] = None
    year: Optional[int] = None
    disc_no: Optional[int] = None
    disc_total: Optional[int] = None
    track_no: Optional[int] = None
    track_total: Optional[int] = None
    id3v23: bool = True
    strip_mb_ids: bool = True


class IntakeCommitRequest(BaseModel):
    library: Literal["movies", "tv", "music"]
    subfolder: Optional[str] = None
    filename: Optional[str] = None
    trigger_refresh: bool = True


@router.get("")
def api_list_intake(limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
    target_db = get_db_path()
    init_db(target_db)
    with db_session(target_db) as conn:
        rows = conn.execute(
            "SELECT * FROM intake_items ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    items = [_row_to_intake(r) for r in rows]
    return {"items": items, "total": len(items)}


@router.post("/upload")
async def api_intake_upload(file: UploadFile = File(...)) -> dict[str, Any]:
    """
    Stream multipart media upload directly to /staging/intake/<intake_id>/<filename>
    in 1 MB chunks, then immediately inspect video (ffprobe + Roku plan) or audio (tags + anomalies).
    """
    settings = get_settings()
    safe_name = _sanitize_filename(file.filename)
    ext = Path(safe_name).suffix.lower()

    if ext in INTAKE_VIDEO_EXTENSIONS:
        kind: Literal["video", "audio"] = "video"
    elif ext in INTAKE_AUDIO_EXTENSIONS:
        kind = "audio"
    else:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported media extension '{ext or '(none)'}'. "
                "Supported video: .mkv, .mp4, .mov, .avi, .ts, .m4v. "
                "Supported audio: .flac, .mp3, .m4a, .dsf, .wav, .ogg, .opus."
            ),
        )

    intake_id = uuid.uuid4().hex[:12]
    intake_dir = settings.staging_root / "intake" / intake_id
    intake_dir.mkdir(parents=True, exist_ok=True)
    dest_path = _resolve_within_staging_intake(intake_dir / safe_name, settings)

    total_written = 0
    try:
        with dest_path.open("wb") as out_fp:
            while True:
                chunk = await file.read(UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                out_fp.write(chunk)
                total_written += len(chunk)
    except Exception as exc:
        shutil.rmtree(intake_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=f"Upload stream failed: {exc}") from exc
    finally:
        await file.close()

    if kind == "video":
        inspect_res = inspect_and_upsert_video_file(
            dest_path,
            library_type="movie",
            library_root=intake_dir,
            db_path=get_db_path(),
            settings=settings,
            force_reprobe=True,
        )
        video_rec = inspect_res["video"]
        video_id = int(video_rec["id"])
        plan = get_video_plan(video_id, db_path=get_db_path(), settings=settings)
        item = _persist_intake_item(
            intake_id=intake_id,
            kind="video",
            source="intake",
            filename=safe_name,
            source_path=dest_path,
            size_bytes=total_written,
            extension=ext,
            format_detected=video_rec.get("container"),
            video_file_id=video_id,
            status="inspected",
        )
        return {
            "intake": item,
            "kind": "video",
            "video": video_rec,
            "plan": plan,
        }

    audio_info = _inspect_audio_file(dest_path)
    item = _persist_intake_item(
        intake_id=intake_id,
        kind="audio",
        source="intake",
        filename=safe_name,
        source_path=dest_path,
        size_bytes=total_written,
        extension=ext,
        format_detected=audio_info["format_detected"],
        status="inspected",
        tags=audio_info["tags"],
        anomalies=audio_info["anomalies"],
    )
    return {
        "intake": item,
        "kind": "audio",
        "audio": audio_info,
    }


@router.post("/path")
def api_intake_path(req: IntakePathRequest) -> dict[str, Any]:
    """Inspect a server path under /media/music, /media/movies, /media/tv, or /staging immediately."""
    settings = get_settings()
    try:
        target_path, root_name = _resolve_within_allowed_roots(req.path, settings)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not target_path.exists() or not target_path.is_file():
        raise HTTPException(status_code=404, detail=f"File not found: {target_path.as_posix()}")

    ext = target_path.suffix.lower()
    size_bytes = int(target_path.stat().st_size)
    intake_id = f"path_{uuid.uuid4().hex[:10]}"

    if ext in INTAKE_VIDEO_EXTENSIONS:
        lib_type = "tv" if root_name == "tv" else "movie"
        lib_root = settings.tv_root if lib_type == "tv" else settings.movies_root
        inspect_res = inspect_and_upsert_video_file(
            target_path,
            library_type=lib_type,
            library_root=lib_root,
            db_path=get_db_path(),
            settings=settings,
            force_reprobe=True,
        )
        video_rec = inspect_res["video"]
        video_id = int(video_rec["id"])
        plan = get_video_plan(video_id, db_path=get_db_path(), settings=settings)
        item = _persist_intake_item(
            intake_id=intake_id,
            kind="video",
            source="path",
            filename=target_path.name,
            source_path=target_path,
            size_bytes=size_bytes,
            extension=ext,
            format_detected=video_rec.get("container"),
            video_file_id=video_id,
            status="inspected",
        )
        return {"intake": item, "kind": "video", "video": video_rec, "plan": plan}

    if ext in INTAKE_AUDIO_EXTENSIONS:
        audio_info = _inspect_audio_file(target_path)
        item = _persist_intake_item(
            intake_id=intake_id,
            kind="audio",
            source="path",
            filename=target_path.name,
            source_path=target_path,
            size_bytes=size_bytes,
            extension=ext,
            format_detected=audio_info["format_detected"],
            status="inspected",
            tags=audio_info["tags"],
            anomalies=audio_info["anomalies"],
        )
        return {"intake": item, "kind": "audio", "audio": audio_info}

    raise HTTPException(status_code=400, detail=f"Unsupported media extension '{ext or '(none)'}'")


@router.post("/{intake_id}/audio/apply")
def api_intake_audio_apply(intake_id: str, req: IntakeAudioApplyRequest) -> dict[str, Any]:
    """Apply inline tag edits to an uploaded or path-inspected audio file."""
    settings = get_settings()
    target_db = get_db_path()
    init_db(target_db)
    with db_session(target_db) as conn:
        row = conn.execute(
            "SELECT * FROM intake_items WHERE intake_id = ?",
            (intake_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Intake item not found")
    if row["kind"] != "audio":
        raise HTTPException(status_code=400, detail="Intake item is not an audio file")

    try:
        audio_path, _ = _resolve_within_allowed_roots(str(row["output_path"] or row["source_path"]), settings)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    if not audio_path.is_file():
        raise HTTPException(status_code=404, detail="Audio file no longer exists on disk")

    tag_payload: dict[str, Any] = {}
    for field_name in (
        "album_artist",
        "artist",
        "album",
        "title",
        "year",
        "disc_no",
        "disc_total",
        "track_no",
        "track_total",
    ):
        val = getattr(req, field_name)
        if val is not None:
            tag_payload[field_name] = val

    result = write_audio_tags(audio_path, tag_payload, strip_mb_ids=req.strip_mb_ids)
    if not result.ok:
        raise HTTPException(
            status_code=400,
            detail=result.error or result.message or f"Tag write failed ({result.status})",
        )

    refreshed = _inspect_audio_file(audio_path)
    now = _utc_now_iso()
    with db_write_session(target_db) as conn:
        conn.execute(
            """
            UPDATE intake_items
            SET status = 'fixed', tags_json = ?, anomalies_json = ?, updated_at = ?
            WHERE intake_id = ?
            """,
            (
                json.dumps(refreshed["tags"]),
                json.dumps(refreshed["anomalies"]),
                now,
                intake_id,
            ),
        )
        updated_row = conn.execute(
            "SELECT * FROM intake_items WHERE intake_id = ?",
            (intake_id,),
        ).fetchone()

    return {
        "intake": _row_to_intake(updated_row),
        "write_result": result.to_dict(),
        "audio": refreshed,
    }


@router.get("/{intake_id}/download")
def api_intake_download(intake_id: str) -> FileResponse:
    """Stream the converted or fixed intake output file back to the user's browser."""
    settings = get_settings()
    target_db = get_db_path()
    init_db(target_db)
    with db_session(target_db) as conn:
        row = conn.execute(
            "SELECT * FROM intake_items WHERE intake_id = ?",
            (intake_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Intake item not found")

        # If a completed video job produced an updated file, prefer that path
        candidate_str = str(row["output_path"] or row["source_path"])
        if row["video_file_id"] is not None:
            job_row = conn.execute(
                """
                SELECT target_output_path FROM video_jobs
                WHERE video_file_id = ? AND status = 'completed'
                ORDER BY id DESC LIMIT 1
                """,
                (row["video_file_id"],),
            ).fetchone()
            if job_row and job_row["target_output_path"]:
                candidate_str = str(job_row["target_output_path"])

    try:
        download_path, _ = _resolve_within_allowed_roots(candidate_str, settings)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    if not download_path.is_file():
        raise HTTPException(status_code=404, detail="Output file is not available for download")

    return FileResponse(
        path=str(download_path),
        filename=download_path.name,
        media_type="application/octet-stream",
    )


@router.post("/{intake_id}/commit")
async def api_intake_commit(intake_id: str, req: IntakeCommitRequest) -> dict[str, Any]:
    """
    Move a verified intake output from /staging/intake/ into the chosen library root
    (/media/movies, /media/tv, or /media/music) and trigger Jellyfin + Radarr/Sonarr rescan.
    """
    settings = get_settings()
    target_db = get_db_path()
    init_db(target_db)

    with db_session(target_db) as conn:
        row = conn.execute(
            "SELECT * FROM intake_items WHERE intake_id = ?",
            (intake_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Intake item not found")

        source_str = str(row["output_path"] or row["source_path"])
        if row["video_file_id"] is not None:
            job_row = conn.execute(
                """
                SELECT target_output_path FROM video_jobs
                WHERE video_file_id = ? AND status = 'completed'
                ORDER BY id DESC LIMIT 1
                """,
                (row["video_file_id"],),
            ).fetchone()
            if job_row and job_row["target_output_path"]:
                source_str = str(job_row["target_output_path"])

    try:
        src_path = _resolve_within_staging_intake(Path(source_str), settings)
    except PermissionError as exc:
        raise HTTPException(
            status_code=403,
            detail="Only staged intake files under /staging/intake/ can be committed to a library root",
        ) from exc

    if not src_path.is_file():
        raise HTTPException(status_code=404, detail="Staged intake file not found on disk")

    root_map = {
        "movies": settings.movies_root,
        "tv": settings.tv_root,
        "music": settings.music_root,
    }
    dest_root = root_map[req.library].resolve()
    subpath = _sanitize_relative_subpath(req.subfolder)
    target_name = _sanitize_filename(req.filename or src_path.name)
    if Path(target_name).suffix.lower() != src_path.suffix.lower():
        target_name = f"{Path(target_name).stem}{src_path.suffix}"

    dest_dir = (dest_root / subpath).resolve()
    try:
        dest_dir.relative_to(dest_root)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Destination escapes target library root") from exc

    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = (dest_dir / target_name).resolve()
    try:
        dest_path.relative_to(dest_root)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Destination filename escapes target library root") from exc

    if dest_path.exists():
        stem = dest_path.stem
        dest_path = dest_dir / f"{stem}_{intake_id[:6]}{dest_path.suffix}"

    shutil.move(str(src_path), str(dest_path))

    now = _utc_now_iso()
    with db_write_session(target_db) as conn:
        conn.execute(
            """
            UPDATE intake_items
            SET status = 'committed',
                output_path = ?,
                committed_library = ?,
                committed_path = ?,
                updated_at = ?
            WHERE intake_id = ?
            """,
            (dest_path.as_posix(), req.library, dest_path.as_posix(), now, intake_id),
        )
        if row["video_file_id"] is not None:
            conn.execute(
                """
                UPDATE video_files
                SET file_path = ?, path = ?, source = 'library',
                    library_type = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    dest_path.as_posix(),
                    dest_path.as_posix(),
                    "tv" if req.library == "tv" else "movie",
                    now,
                    row["video_file_id"],
                ),
            )
        updated_row = conn.execute(
            "SELECT * FROM intake_items WHERE intake_id = ?",
            (intake_id,),
        ).fetchone()

    notifications: dict[str, Any] = {"jellyfin": None, "arr": None}
    if req.trigger_refresh:
        jf_scope = "music" if req.library == "music" else "video"
        try:
            jf_res = await async_trigger_jellyfin_refresh(scope=jf_scope, db_path=target_db)
            notifications["jellyfin"] = jf_res.model_dump() if hasattr(jf_res, "model_dump") else jf_res
        except Exception as exc:
            notifications["jellyfin"] = {"triggered": False, "detail": str(exc)}
        if req.library in {"movies", "tv"}:
            try:
                notifications["arr"] = sync_arr_libraries(db_path=target_db)
            except Exception as exc:
                notifications["arr"] = {"status": "skipped", "detail": str(exc)}

    return {
        "intake": _row_to_intake(updated_row),
        "committed_path": dest_path.as_posix(),
        "library": req.library,
        "notifications": notifications,
    }
