from __future__ import annotations

import json
import os
import threading
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import BackgroundTasks, Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .arr_client import (
    handle_radarr_webhook,
    handle_sonarr_webhook,
    list_arr_events,
    sync_arr_libraries,
    verify_webhook_secret,
)
from .config import get_settings, resolve_static_dir
from .db import db_session, get_db_path, init_db
from .intake import router as intake_router
from .models import (
    AlbumBlock,
    AliasCreateRequest,
    AliasesResponse,
    AliasUpdateRequest,
    ArtistAliasEntry,
    ArtistChannel,
    ArtistVariantCount,
    AuditAlbumsResponse,
    AuditArtistsResponse,
    AuditSummary,
    BatchApproveRequest,
    BatchApproveResponse,
    Control4AckResponse,
    DiscModeLiteral,
    DiscNormalizationPreviewResponse,
    DismissFindingRequest,
    ExecuteBatchRequest,
    ExecutionBatchListResponse,
    ExecutionBatchRecord,
    ExecutionPreflightResponse,
    FilterType,
    GenerateProposalsRequest,
    GenerateProposalsResponse,
    HealthResponse,
    IssueType,
    JellyfinSyncResponse,
    MusicApplyRequest,
    MusicAuditFindingRecord,
    MusicAuditFindingsResponse,
    MusicAuditRunResponse,
    MusicFoldersResponse,
    MusicRollbackBatchRecord,
    MusicRollbackExecuteResponse,
    MusicRollbackListResponse,
    MusicScanResponse,
    ProposalKindFilter,
    ProposalListResponse,
    ProposalPatchRequest,
    ProposalRecord,
    ProposalStatusFilter,
    RollbackBatchResponse,
    ScanRunStatus,
    ArrEventsResponse,
    ArrSyncResponse,
    SyncStatusResponse,
    SystemInfoResponse,
    TrackRecord,
    VideoJobBackupDeleteResponse,
    VideoJobCreateRequest,
    VideoJobCreateResponse,
    VideoJobListResponse,
    VideoJobRecord,
    VideoJobRollbackResponse,
    VideoLibraryResponse,
    VideoOriginOverrideRequest,
    VideoScanRequest,
    VideoScanResponse,
)
from .disc_normalizer import build_disc_normalization_preview
from .music_auditor import (
    dismiss_music_audit_finding,
    list_music_audit_findings,
    reopen_music_audit_finding,
    run_music_audit,
)
from .music_sovereignty import list_music_folders, scan_music_sovereignty
from .system_info import build_system_info
from .proposals import (
    batch_approve_proposals,
    delete_alias_entry,
    generate_proposals,
    list_aliases,
    list_proposals,
    update_alias_entry,
    update_proposal,
    upsert_alias_mapping,
)
from .rollback import (
    build_execution_preflight,
    execute_approved_batch,
    finish_atomic_batch_live,
    get_atomic_batch_live,
    get_execution_batch,
    get_music_rollback_batch,
    list_execution_batches,
    list_music_rollback_batches,
    rollback_execution_batch,
    rollback_music_batch,
    start_music_apply_job,
)
from .scanner import (
    create_scan_run,
    execute_scan,
    get_mount_statuses,
    is_missing_or_noisy_album_artist,
    normalize_album_key,
    normalize_artist_key,
)
from .sync import (
    JellyfinScope,
    async_poll_jellyfin_scan_status,
    async_trigger_jellyfin_refresh,
    get_sync_status,
    mark_control4_scanned,
)
from .c4_rebuild import get_c4_rebuild_status, start_c4_rebuild
from .video_auditor import (
    get_video_plan,
    list_video_library,
    override_video_origin,
    scan_video_libraries,
)
from .video_worker import (
    InsufficientDiskSpaceError,
    delete_job_backup,
    get_auto_wipe_backup_pref,
    purge_all_video_backups,
    set_auto_wipe_backup_pref,
    enqueue_video_jobs,
    get_video_job,
    get_video_worker,
    list_video_jobs,
    rollback_video_job,
)

_scan_lock = threading.Lock()
_active_scan_id: Optional[int] = None
_db_journal_mode: str = "wal"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _db_journal_mode
    _db_journal_mode = init_db()
    worker = get_video_worker()
    await worker.start(db_path=get_db_path())
    try:
        yield
    finally:
        await worker.stop()


app = FastAPI(
    title="MM — Media Medic",
    version="1.0.0-pass6",
    lifespan=lifespan,
)
app.include_router(intake_router)


def _row_to_scan_status(row) -> ScanRunStatus:
    if row is None:
        return ScanRunStatus(status="idle")
    return ScanRunStatus(
        id=row["id"],
        status=row["status"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
        total_files=row["total_files"],
        scanned_files=row["scanned_files"],
        current_root=row["current_root"],
        error_message=row["error_message"],
    )


def _get_latest_completed_run_id(conn) -> Optional[int]:
    row = conn.execute(
        "SELECT id FROM scan_runs WHERE status = 'completed' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return int(row["id"]) if row else None


def _background_scan_worker(run_id: int) -> None:
    global _active_scan_id
    try:
        execute_scan(db_path=get_db_path(), run_id=run_id)
    finally:
        with _scan_lock:
            if _active_scan_id == run_id:
                _active_scan_id = None


def _build_audit_views(conn, run_id: int) -> tuple[list[ArtistChannel], list[AlbumBlock]]:
    track_rows = conn.execute(
        """
        SELECT id, path, library_root, folder_path, format, artist, album_artist,
               album, title, track_no, disc_no, year, bitrate, mtime, file_size
        FROM tracks
        WHERE scan_run_id = ?
        ORDER BY library_root, album, disc_no, track_no, path
        """,
        (run_id,),
    ).fetchall()

    issue_rows = conn.execute(
        """
        SELECT issue_type, entity_key, display_name, summary, details_json
        FROM audit_issues
        WHERE scan_run_id = ?
        """,
        (run_id,),
    ).fetchall()

    split_issues_by_key: dict[str, dict] = {}
    duplicate_issues_by_artist: dict[str, dict] = {}
    missing_track_ids: set[int] = set()

    for issue in issue_rows:
        details = json.loads(issue["details_json"])
        if issue["issue_type"] == "split_album":
            split_issues_by_key[issue["entity_key"]] = details
        elif issue["issue_type"] == "artist_duplicate":
            duplicate_issues_by_artist[details["artist_key"]] = details
        elif issue["issue_type"] == "missing_album_artist":
            missing_track_ids.add(int(details["track_id"]))

    # Group tracks into album blocks
    album_groups: dict[str, list] = defaultdict(list)
    for row in track_rows:
        alb_norm = normalize_album_key(row["album"]) or f"__untagged__::{row['folder_path']}"
        key = f"{row['library_root']}::{alb_norm}"
        album_groups[key].append(row)

    album_blocks: list[AlbumBlock] = []
    albums_by_artist_key: dict[str, list[AlbumBlock]] = defaultdict(list)
    artist_variant_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    artist_track_counts: dict[str, int] = defaultdict(int)
    artist_missing_counts: dict[str, int] = defaultdict(int)

    for album_key, rows in album_groups.items():
        tracks: list[TrackRecord] = []
        formats_set: set[str] = set()
        distinct_aa: set[str] = set()
        distinct_artists: set[str] = set()
        album_issue_types: set[IssueType] = set()
        album_issue_reasons: list[str] = []

        split_detail = split_issues_by_key.get(album_key)
        if split_detail:
            album_issue_types.add("split_album")
            album_issue_reasons.extend(split_detail.get("reasons", []))

        has_missing_aa = False
        has_dup_artist = False

        for r in rows:
            t_issues: list[str] = []
            if split_detail:
                t_issues.append("split_album")
            is_missing, _ = is_missing_or_noisy_album_artist(r["album_artist"], r["artist"])
            if r["id"] in missing_track_ids or is_missing:
                t_issues.append("missing_album_artist")
                has_missing_aa = True

            primary_name = (r["album_artist"] or r["artist"] or "Unknown Artist").strip()
            artist_key = normalize_artist_key(primary_name) or "unknown"
            if artist_key in duplicate_issues_by_artist:
                t_issues.append("artist_duplicate")
                has_dup_artist = True

            if r["album_artist"] and r["album_artist"].strip():
                distinct_aa.add(r["album_artist"].strip())
                artist_variant_counts[normalize_artist_key(r["album_artist"]) or "unknown"][r["album_artist"]] += 1
            if r["artist"] and r["artist"].strip():
                distinct_artists.add(r["artist"].strip())
                a_key = normalize_artist_key(r["artist"]) or "unknown"
                if r["artist"] != r["album_artist"]:
                    artist_variant_counts[a_key][r["artist"]] += 1

            artist_track_counts[artist_key] += 1
            if is_missing:
                artist_missing_counts[artist_key] += 1

            formats_set.add(r["format"].upper())
            tracks.append(
                TrackRecord(
                    id=r["id"],
                    path=r["path"],
                    library_root=r["library_root"],
                    folder_path=r["folder_path"],
                    format=r["format"].upper(),
                    artist=r["artist"],
                    album_artist=r["album_artist"],
                    album=r["album"],
                    title=r["title"],
                    track_no=r["track_no"],
                    disc_no=r["disc_no"],
                    year=r["year"],
                    bitrate=r["bitrate"],
                    mtime=r["mtime"],
                    file_size=r["file_size"],
                    issues=t_issues,
                )
            )

        if has_missing_aa:
            album_issue_types.add("missing_album_artist")
            album_issue_reasons.append("One or more tracks lack a clean Album Artist tag")
        if has_dup_artist:
            album_issue_types.add("artist_duplicate")
            album_issue_reasons.append("Associated artist has multiple spelling/token variants")

        years = [r["year"] for r in rows if r["year"]]
        album_title = rows[0]["album"] or Path(rows[0]["folder_path"]).name or "(Untitled Album)"
        display_aa = sorted(distinct_aa)[0] if len(distinct_aa) == 1 else (
            "Multiple Album Artists" if len(distinct_aa) > 1 else (sorted(distinct_artists)[0] if distinct_artists else "(Missing Album Artist)")
        )

        block = AlbumBlock(
            album_key=album_key,
            album=album_title,
            album_artist=display_aa,
            library_root=rows[0]["library_root"],
            folder_path=rows[0]["folder_path"],
            year=min(years) if years else None,
            track_count=len(tracks),
            formats=sorted(formats_set),
            issue_types=sorted(album_issue_types),
            issue_reasons=album_issue_reasons,
            distinct_album_artists=sorted(distinct_aa) if distinct_aa else ["(missing)"],
            distinct_artists=sorted(distinct_artists),
            tracks=tracks,
        )
        album_blocks.append(block)

        # Assign album block to primary artist channel
        anchor_artist = sorted(distinct_aa)[0] if distinct_aa else (sorted(distinct_artists)[0] if distinct_artists else "Unknown Artist")
        anchor_key = normalize_artist_key(anchor_artist) or "unknown"
        albums_by_artist_key[anchor_key].append(block)

    # Build artist channels
    all_artist_keys = set(albums_by_artist_key.keys()) | set(duplicate_issues_by_artist.keys())
    artist_channels: list[ArtistChannel] = []
    for a_key in sorted(all_artist_keys):
        dup_detail = duplicate_issues_by_artist.get(a_key)
        if dup_detail:
            raw_variants = [
                ArtistVariantCount(name=v["name"], track_count=v["track_count"])
                for v in dup_detail.get("variants", [])
            ]
            canonical_display = dup_detail.get("canonical_guess") or (raw_variants[0].name if raw_variants else a_key)
        else:
            v_map = artist_variant_counts.get(a_key, {})
            sorted_v = sorted(v_map.items(), key=lambda kv: (-kv[1], kv[0].lower()))
            raw_variants = [ArtistVariantCount(name=n, track_count=c) for n, c in sorted_v]
            canonical_display = raw_variants[0].name if raw_variants else "Unknown Artist"

        channel_albums = sorted(
            albums_by_artist_key.get(a_key, []),
            key=lambda b: (0 if b.issue_types else 1, b.album.lower()),
        )
        split_count = sum(1 for b in channel_albums if "split_album" in b.issue_types)
        missing_count = artist_missing_counts.get(a_key, 0)
        has_dups = len(raw_variants) > 1 or dup_detail is not None

        channel_issues: set[IssueType] = set()
        if split_count > 0:
            channel_issues.add("split_album")
        if has_dups:
            channel_issues.add("artist_duplicate")
        if missing_count > 0:
            channel_issues.add("missing_album_artist")

        artist_channels.append(
            ArtistChannel(
                artist_key=a_key,
                canonical_display=canonical_display,
                raw_variants=raw_variants,
                variant_count=len(raw_variants),
                track_count=artist_track_counts.get(a_key, sum(b.track_count for b in channel_albums)),
                album_count=len(channel_albums),
                split_album_count=split_count,
                missing_album_artist_count=missing_count,
                has_duplicate_variants=has_dups,
                issue_types=sorted(channel_issues),
                albums=channel_albums,
            )
        )

    artist_channels.sort(
        key=lambda ch: (
            0 if ch.issue_types else 1,
            -len(ch.issue_types),
            -ch.split_album_count,
            ch.canonical_display.lower(),
        )
    )
    album_blocks.sort(
        key=lambda b: (0 if b.issue_types else 1, -len(b.issue_types), b.album.lower())
    )
    return artist_channels, album_blocks


@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    mounts = get_mount_statuses()
    mode = "read-write" if any(m.writable for m in mounts) else "read-only"
    cfg = get_settings()
    return HealthResponse(
        status="ok",
        service="media-medic",
        app_name=cfg.app_name,
        short_name=cfg.app_short,
        pass_stage="mm-pass-1",
        mode=mode,
        db_mode=_db_journal_mode,
        mounts=mounts,
    )


# ---------------------------------------------------------------------------
# MM Pass 1 Endpoints — System Info & Music Folder Sovereignty
# ---------------------------------------------------------------------------


@app.get("/api/system/info", response_model=SystemInfoResponse)
def api_system_info() -> SystemInfoResponse:
    return SystemInfoResponse(**build_system_info())


@app.post("/api/music/scan", response_model=MusicScanResponse)
def api_music_scan() -> MusicScanResponse:
    return MusicScanResponse(**scan_music_sovereignty(db_path=get_db_path()))


@app.get("/api/music/folders", response_model=MusicFoldersResponse)
def api_music_folders(
    role: Optional[str] = Query(None, max_length=64),
    q: str = Query("", max_length=200),
) -> MusicFoldersResponse:
    return MusicFoldersResponse(
        **list_music_folders(db_path=get_db_path(), role=role, q=q)
    )


# ---------------------------------------------------------------------------
# MM Pass 2 Endpoints — Music Anomaly Auditor & Disc/Box-Set Normalization
# ---------------------------------------------------------------------------


@app.post("/api/music/audit/run", response_model=MusicAuditRunResponse)
def api_music_audit_run() -> MusicAuditRunResponse:
    return MusicAuditRunResponse(**run_music_audit(db_path=get_db_path()))


@app.get("/api/music/audit/findings", response_model=MusicAuditFindingsResponse)
def api_music_audit_findings(
    code: Optional[str] = Query(None, max_length=64),
    severity: Optional[str] = Query(None, max_length=16),
    status: str = Query("open", max_length=16),
    q: str = Query("", max_length=200),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
) -> MusicAuditFindingsResponse:
    try:
        payload = list_music_audit_findings(
            db_path=get_db_path(),
            code=code,
            severity=severity,
            status=status,
            q=q,
            page=page,
            page_size=page_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return MusicAuditFindingsResponse(**payload)


@app.post("/api/music/audit/findings/{finding_id}/dismiss", response_model=MusicAuditFindingRecord)
def api_dismiss_music_audit_finding(
    finding_id: int,
    payload: Optional[DismissFindingRequest] = None,
) -> MusicAuditFindingRecord:
    req = payload or DismissFindingRequest()
    updated = dismiss_music_audit_finding(
        finding_id,
        reason=req.reason,
        db_path=get_db_path(),
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Audit finding not found")
    return MusicAuditFindingRecord(**updated)


@app.post("/api/music/audit/findings/{finding_id}/reopen", response_model=MusicAuditFindingRecord)
def api_reopen_music_audit_finding(
    finding_id: int,
) -> MusicAuditFindingRecord:
    updated = reopen_music_audit_finding(
        finding_id,
        db_path=get_db_path(),
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Audit finding not found")
    return MusicAuditFindingRecord(**updated)


@app.get("/api/music/disc-normalization/preview", response_model=DiscNormalizationPreviewResponse)
def api_disc_normalization_preview(
    mode: DiscModeLiteral = Query("TAG_ONLY"),
    only_actionable: bool = Query(True),
) -> DiscNormalizationPreviewResponse:
    try:
        payload = build_disc_normalization_preview(
            db_path=get_db_path(),
            mode=mode,
            only_actionable=only_actionable,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return DiscNormalizationPreviewResponse(**payload)


@app.post("/api/scan", response_model=ScanRunStatus, status_code=202)
def trigger_scan(background_tasks: BackgroundTasks) -> ScanRunStatus:
    global _active_scan_id
    with _scan_lock:
        if _active_scan_id is not None:
            with db_session() as conn:
                row = conn.execute(
                    "SELECT * FROM scan_runs WHERE id = ?", (_active_scan_id,)
                ).fetchone()
                if row and row["status"] == "running":
                    return _row_to_scan_status(row)

        run_id = create_scan_run(get_db_path())
        _active_scan_id = run_id

    background_tasks.add_task(_background_scan_worker, run_id)
    with db_session() as conn:
        row = conn.execute("SELECT * FROM scan_runs WHERE id = ?", (run_id,)).fetchone()
    return _row_to_scan_status(row)


@app.get("/api/scan/status", response_model=ScanRunStatus)
def scan_status() -> ScanRunStatus:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM scan_runs ORDER BY id DESC LIMIT 1").fetchone()
    return _row_to_scan_status(row)


@app.get("/api/audit/summary", response_model=AuditSummary)
def audit_summary() -> AuditSummary:
    mounts = get_mount_statuses()
    mode = "read-write" if any(m.writable for m in mounts) else "read-only"
    with db_session() as conn:
        last_run_row = conn.execute(
            "SELECT * FROM scan_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        completed_id = _get_latest_completed_run_id(conn)
        if completed_id is None:
            return AuditSummary(
                mode=mode,
                last_scan_run=_row_to_scan_status(last_run_row) if last_run_row else None,
                mounts=mounts,
            )

        total_tracks = int(
            conn.execute(
                "SELECT COUNT(*) FROM tracks WHERE scan_run_id = ?", (completed_id,)
            ).fetchone()[0]
        )
        split_albums_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM audit_issues WHERE scan_run_id = ? AND issue_type = 'split_album'",
                (completed_id,),
            ).fetchone()[0]
        )
        missing_aa_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM audit_issues WHERE scan_run_id = ? AND issue_type = 'missing_album_artist'",
                (completed_id,),
            ).fetchone()[0]
        )
        dup_rows = conn.execute(
            "SELECT details_json FROM audit_issues WHERE scan_run_id = ? AND issue_type = 'artist_duplicate'",
            (completed_id,),
        ).fetchall()
        dup_groups = len(dup_rows)
        dup_variants = sum(len(json.loads(r["details_json"]).get("variants", [])) for r in dup_rows)

        channels, albums = _build_audit_views(conn, completed_id)

        return AuditSummary(
            mode=mode,
            total_tracks=total_tracks,
            total_artists=len(channels),
            total_albums=len(albums),
            split_albums_count=split_albums_count,
            duplicate_artist_groups_count=dup_groups,
            duplicate_artist_variants_count=dup_variants,
            missing_album_artist_count=missing_aa_count,
            last_scan_run=_row_to_scan_status(last_run_row) if last_run_row else None,
            mounts=mounts,
        )


@app.get("/api/audit/artists", response_model=AuditArtistsResponse)
def audit_artists(
    filter_type: FilterType = Query("all", alias="filter"),
    q: str = Query("", max_length=200),
) -> AuditArtistsResponse:
    with db_session() as conn:
        completed_id = _get_latest_completed_run_id(conn)
        if completed_id is None:
            return AuditArtistsResponse(items=[], total=0, filter=filter_type, query=q)
        channels, _ = _build_audit_views(conn, completed_id)

    filtered = channels
    if filter_type != "all":
        filtered = [ch for ch in filtered if filter_type in ch.issue_types]
    query_norm = q.strip().lower()
    if query_norm:
        filtered = [
            ch
            for ch in filtered
            if query_norm in ch.canonical_display.lower()
            or any(query_norm in v.name.lower() for v in ch.raw_variants)
            or any(
                query_norm in alb.album.lower() or query_norm in alb.folder_path.lower()
                for alb in ch.albums
            )
        ]

    return AuditArtistsResponse(
        items=filtered, total=len(filtered), filter=filter_type, query=q
    )


@app.get("/api/audit/albums", response_model=AuditAlbumsResponse)
def audit_albums(
    filter_type: FilterType = Query("all", alias="filter"),
    q: str = Query("", max_length=200),
) -> AuditAlbumsResponse:
    with db_session() as conn:
        completed_id = _get_latest_completed_run_id(conn)
        if completed_id is None:
            return AuditAlbumsResponse(items=[], total=0, filter=filter_type, query=q)
        _, albums = _build_audit_views(conn, completed_id)

    filtered = albums
    if filter_type != "all":
        filtered = [b for b in filtered if filter_type in b.issue_types]
    query_norm = q.strip().lower()
    if query_norm:
        filtered = [
            b
            for b in filtered
            if query_norm in b.album.lower()
            or query_norm in b.album_artist.lower()
            or query_norm in b.folder_path.lower()
            or any(
                query_norm in (t.artist or "").lower()
                or query_norm in (t.title or "").lower()
                or query_norm in t.path.lower()
                for t in b.tracks
            )
        ]

    return AuditAlbumsResponse(
        items=filtered, total=len(filtered), filter=filter_type, query=q
    )


# ---------------------------------------------------------------------------
# Pass 2 Endpoints — Normalization Proposals & Canonical Artist Aliases
# ---------------------------------------------------------------------------


@app.post("/api/proposals/generate", response_model=GenerateProposalsResponse)
def api_generate_proposals(
    payload: Optional[GenerateProposalsRequest] = None,
) -> GenerateProposalsResponse:
    req = payload or GenerateProposalsRequest()
    with db_session() as conn:
        return generate_proposals(
            conn,
            similarity_threshold=req.similarity_threshold,
            use_musicbrainz=req.use_musicbrainz,
            use_acoustid=req.use_acoustid,
            preserve_reviewed=req.preserve_reviewed,
        )


@app.get("/api/proposals", response_model=ProposalListResponse)
def api_list_proposals(
    status: ProposalStatusFilter = Query("pending"),
    kind: ProposalKindFilter = Query("all"),
    q: str = Query("", max_length=200),
) -> ProposalListResponse:
    with db_session() as conn:
        return list_proposals(conn, status=status, kind=kind, q=q)


@app.post("/api/proposals/batch-approve", response_model=BatchApproveResponse)
def api_batch_approve_proposals(
    payload: Optional[BatchApproveRequest] = None,
) -> BatchApproveResponse:
    req = payload or BatchApproveRequest()
    with db_session() as conn:
        return batch_approve_proposals(
            conn,
            proposal_ids=req.proposal_ids,
            min_confidence=req.min_confidence,
        )


@app.patch("/api/proposals/{proposal_id}", response_model=ProposalRecord)
def api_patch_proposal(
    proposal_id: int,
    payload: ProposalPatchRequest,
) -> ProposalRecord:
    with db_session() as conn:
        try:
            updated = update_proposal(conn, proposal_id, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Proposal not found")
        return updated


@app.get("/api/aliases", response_model=AliasesResponse)
def api_list_aliases(q: str = Query("", max_length=200)) -> AliasesResponse:
    with db_session() as conn:
        return list_aliases(conn, q=q)


@app.post("/api/aliases", response_model=ArtistAliasEntry, status_code=201)
def api_create_alias(payload: AliasCreateRequest) -> ArtistAliasEntry:
    with db_session() as conn:
        try:
            return upsert_alias_mapping(
                conn,
                canonical_name=payload.canonical_name,
                alias_name=payload.alias_name,
                source=payload.source,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.patch("/api/aliases/{alias_id}", response_model=ArtistAliasEntry)
def api_update_alias(
    alias_id: int,
    payload: AliasUpdateRequest,
) -> ArtistAliasEntry:
    with db_session() as conn:
        try:
            updated = update_alias_entry(
                conn,
                alias_id=alias_id,
                canonical_name=payload.canonical_name,
                alias_name=payload.alias_name,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Alias not found")
        return updated


@app.delete("/api/aliases/{alias_id}")
def api_delete_alias(alias_id: int) -> dict[str, bool]:
    with db_session() as conn:
        deleted = delete_alias_entry(conn, alias_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Alias not found")
        return {"deleted": True}


# ---------------------------------------------------------------------------
# Pass 3 Endpoints — Atomic Batch Execution, Rollback Ledger & Downstream Sync
# ---------------------------------------------------------------------------


@app.get("/api/batches/live")
def api_batches_live() -> dict:
    return get_atomic_batch_live()

@app.get("/api/batches/preflight", response_model=ExecutionPreflightResponse)
def api_batches_preflight() -> ExecutionPreflightResponse:
    with db_session() as conn:
        return build_execution_preflight(conn)


@app.post("/api/batches/execute", response_model=ExecutionBatchRecord, status_code=201)
def api_execute_batch(
    payload: Optional[ExecuteBatchRequest] = None,
) -> ExecutionBatchRecord:
    req = payload or ExecuteBatchRequest()
    with db_session() as conn:
        try:
            try:
                _res = execute_approved_batch(
                    conn,
                    proposal_ids=req.proposal_ids,
                    optimize_artwork=req.optimize_artwork,
                    mirror_control4=req.mirror_control4,
                    relocate_files=req.relocate_files,
                )
                finish_atomic_batch_live(
                    _res.status,
                    batch_id=_res.id,
                    total=_res.total_items,
                    succeeded=_res.succeeded_items,
                    failed=_res.failed_items,
                    art_optimized=_res.artwork_optimized_count,
                )
                return _res
            except Exception as _exc:
                finish_atomic_batch_live("failed", error=str(_exc))
                raise
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/batches", response_model=ExecutionBatchListResponse)
def api_list_batches() -> ExecutionBatchListResponse:
    with db_session() as conn:
        return list_execution_batches(conn)


@app.get("/api/batches/{batch_id}", response_model=ExecutionBatchRecord)
def api_get_batch(batch_id: int) -> ExecutionBatchRecord:
    with db_session() as conn:
        batch = get_execution_batch(conn, batch_id)
        if batch is None:
            raise HTTPException(status_code=404, detail="Execution batch not found")
        return batch


@app.post("/api/batches/{batch_id}/rollback", response_model=RollbackBatchResponse)
def api_rollback_batch(batch_id: int) -> RollbackBatchResponse:
    with db_session() as conn:
        try:
            result = rollback_execution_batch(conn, batch_id)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if result is None:
            raise HTTPException(status_code=404, detail="Execution batch not found")
        return result


# ---------------------------------------------------------------------------
# MM Pass 3 Endpoints — Safe Music Apply Jobs, Atomic Rollback & Dual Sync
# ---------------------------------------------------------------------------


@app.post("/api/music/apply", response_model=MusicRollbackBatchRecord)
def api_music_apply(
    payload: Optional[MusicApplyRequest] = None,
    wait: Optional[bool] = Query(None),
) -> MusicRollbackBatchRecord:
    req = payload or MusicApplyRequest()
    should_wait = req.wait if wait is None else bool(wait)
    raw_items = (
        [item.model_dump(exclude_none=True) for item in req.items]
        if req.items is not None
        else None
    )
    try:
        batch = start_music_apply_job(
            db_path=get_db_path(),
            items=raw_items,
            finding_ids=req.finding_ids,
            proposal_ids=req.proposal_ids,
            description=req.description,
            relocate_files=req.relocate_files,
            strip_mb_ids=req.strip_mb_ids,
            trigger_jellyfin_refresh_flag=req.trigger_jellyfin_refresh,
            wait=should_wait,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return MusicRollbackBatchRecord(**batch)


@app.get("/api/music/jobs/{job_id}", response_model=MusicRollbackBatchRecord)
def api_music_job_status(job_id: str) -> MusicRollbackBatchRecord:
    batch = get_music_rollback_batch(
        db_path=get_db_path(),
        job_id=job_id,
        include_items=True,
    )
    if batch is None:
        raise HTTPException(status_code=404, detail="Music apply job not found")
    return MusicRollbackBatchRecord(**batch)


@app.get("/api/music/rollback", response_model=MusicRollbackListResponse)
def api_music_rollback_list(
    limit: int = Query(50, ge=1, le=200),
) -> MusicRollbackListResponse:
    return MusicRollbackListResponse(
        **list_music_rollback_batches(db_path=get_db_path(), limit=limit)
    )


@app.get("/api/music/rollback/{batch_id}", response_model=MusicRollbackBatchRecord)
def api_music_rollback_detail(batch_id: int) -> MusicRollbackBatchRecord:
    batch = get_music_rollback_batch(
        db_path=get_db_path(),
        batch_id=batch_id,
        include_items=True,
    )
    if batch is None:
        raise HTTPException(status_code=404, detail="Music rollback batch not found")
    return MusicRollbackBatchRecord(**batch)


@app.post("/api/music/rollback/{batch_id}", response_model=MusicRollbackExecuteResponse)
def api_music_rollback_execute(batch_id: int) -> MusicRollbackExecuteResponse:
    try:
        result = rollback_music_batch(batch_id, db_path=get_db_path())
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Music rollback batch not found")
    return MusicRollbackExecuteResponse(**result)


@app.get("/api/sync/status", response_model=SyncStatusResponse)
async def api_sync_status() -> SyncStatusResponse:
    jf_poll = await async_poll_jellyfin_scan_status()
    with db_session() as conn:
        return get_sync_status(conn, poll_jellyfin=False, jellyfin_poll_result=jf_poll)


@app.post("/api/sync/jellyfin/refresh", response_model=JellyfinSyncResponse)
async def api_sync_jellyfin_refresh(
    scope: JellyfinScope = Query("music"),
) -> JellyfinSyncResponse:
    try:
        return await async_trigger_jellyfin_refresh(scope=scope, db_path=get_db_path())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/sync/jellyfin", response_model=JellyfinSyncResponse)
async def api_sync_jellyfin() -> JellyfinSyncResponse:
    try:
        return await async_trigger_jellyfin_refresh(scope="music", db_path=get_db_path())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/sync/control4/mark-scanned", response_model=Control4AckResponse)
def api_sync_control4_mark_scanned() -> Control4AckResponse:
    return Control4AckResponse(**mark_control4_scanned(db_path=get_db_path()))

@app.post("/api/sync/control4/rebuild")
def api_sync_control4_rebuild() -> dict:
    return start_c4_rebuild(
        on_complete=lambda: mark_control4_scanned(db_path=get_db_path())
    )


@app.get("/api/sync/control4/rebuild/status")
def api_sync_control4_rebuild_status() -> dict:
    return get_c4_rebuild_status()


# ---------------------------------------------------------------------------
# MM Pass 4 Routes — Radarr/Sonarr Integration, Video Inspector & Foreign-Film Engine
# ---------------------------------------------------------------------------


@app.post("/api/webhooks/radarr")
async def api_webhook_radarr(
    request: Request,
    payload: dict = Body(...),
) -> dict:
    try:
        verify_webhook_secret(request.headers)
        return handle_radarr_webhook(payload, db_path=get_db_path())
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/webhooks/sonarr")
async def api_webhook_sonarr(
    request: Request,
    payload: dict = Body(...),
) -> dict:
    try:
        verify_webhook_secret(request.headers)
        return handle_sonarr_webhook(payload, db_path=get_db_path())
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/arr/sync", response_model=ArrSyncResponse)
def api_arr_sync() -> ArrSyncResponse:
    return ArrSyncResponse(**sync_arr_libraries(db_path=get_db_path()))


@app.get("/api/arr/events", response_model=ArrEventsResponse)
def api_arr_events(
    source: Optional[str] = Query(default=None),
    limit: int = Query(50, ge=1, le=200),
) -> ArrEventsResponse:
    return ArrEventsResponse(**list_arr_events(source=source, limit=limit, db_path=get_db_path()))


@app.post("/api/video/scan", response_model=VideoScanResponse)
def api_video_scan(
    req: Optional[VideoScanRequest] = Body(default=None),
) -> VideoScanResponse:
    lib = req.library if req else "all"
    force = req.force_reprobe if req else False
    return VideoScanResponse(
        **scan_video_libraries(
            library_filter=lib,
            force_reprobe=force,
            db_path=get_db_path(),
        )
    )


@app.get("/api/video/library", response_model=VideoLibraryResponse)
def api_video_library(
    status: Optional[str] = Query(default=None),
    foreign: Optional[bool] = Query(default=None),
    library: Optional[str] = Query(default=None),
    q: str = Query(default=""),
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> VideoLibraryResponse:
    return VideoLibraryResponse(
        **list_video_library(
            status=status,
            foreign=foreign,
            library=library,
            q=q,
            limit=limit,
            offset=offset,
            db_path=get_db_path(),
        )
    )


@app.get("/api/video/{video_id}/plan")
def api_video_plan(
    video_id: int,
    keep_lossless: Optional[bool] = Query(default=None),
    default_audio: Optional[str] = Query(default=None),
) -> dict:
    plan = get_video_plan(
        video_id,
        keep_lossless=keep_lossless,
        foreign_default_audio=default_audio,
        db_path=get_db_path(),
    )
    if plan is None:
        raise HTTPException(status_code=404, detail="Video file not found")
    return plan


@app.patch("/api/video/{video_id}/origin")
@app.post("/api/video/files/{video_id}/confirm-origin")
def api_video_override_origin(
    video_id: int,
    req: VideoOriginOverrideRequest,
) -> dict:
    try:
        updated = override_video_origin(
            video_id,
            origin_lang=req.origin_lang,
            default_audio=req.default_audio,
            db_path=get_db_path(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="Video file not found")
    return updated


@app.get("/api/settings/runtime")
def api_get_runtime_settings() -> dict:
    cfg = get_settings()
    return {
        "arr_auto_remux_on_import": cfg.arr_auto_remux_on_import,
        "keep_lossless_audio_default": cfg.keep_lossless_audio_default,
        "foreign_default_audio": cfg.foreign_default_audio,
        "always_use_staging": cfg.always_use_staging,
        "external_enrichment_default": cfg.external_enrichment_default,
        "relocate_files_default": cfg.relocate_files_default,
        "min_free_space_multiplier": cfg.min_free_space_multiplier,
        "staging_space_multiplier": cfg.staging_space_multiplier,
        "video_max_concurrency": cfg.video_max_concurrency,
        "video_transcode_hw_accel": cfg.video_transcode_hw_accel,
    }


@app.patch("/api/settings/runtime")
def api_patch_runtime_settings(payload: dict = Body(...)) -> dict:
    bool_env_map = {
        "arr_auto_remux_on_import": "ARR_AUTO_REMUX_ON_IMPORT",
        "keep_lossless_audio_default": "KEEP_LOSSLESS_AUDIO_DEFAULT",
        "always_use_staging": "ALWAYS_USE_STAGING",
        "external_enrichment_default": "EXTERNAL_ENRICHMENT_DEFAULT",
        "relocate_files_default": "RELOCATE_FILES_DEFAULT",
    }
    for key, env_key in bool_env_map.items():
        if key in payload and isinstance(payload[key], bool):
            os.environ[env_key] = "true" if payload[key] else "false"
    if payload.get("foreign_default_audio") in {"original", "english"}:
        os.environ["FOREIGN_DEFAULT_AUDIO"] = str(payload["foreign_default_audio"])
    if payload.get("video_transcode_hw_accel") in {"cpu", "nvenc", "qsv"}:
        os.environ["VIDEO_TRANSCODE_HW_ACCEL"] = str(payload["video_transcode_hw_accel"])
    return api_get_runtime_settings()


# ---------------------------------------------------------------------------
# MM Pass 5 Routes — Video Remux & Conversion Worker, Rollback & Backup Cleanup
# ---------------------------------------------------------------------------


@app.post("/api/video/jobs", response_model=VideoJobCreateResponse)
def api_create_video_jobs(req: VideoJobCreateRequest):
    ids = req.resolved_ids()
    if not ids:
        raise HTTPException(status_code=400, detail="Provide at least one video_file_id")
    try:
        result = enqueue_video_jobs(
            ids,
            allow_video_transcode=req.allow_video_transcode,
            hw_accel=req.hw_accel,
            keep_lossless=req.keep_lossless,
            foreign_default_audio=req.foreign_default_audio,
            db_path=get_db_path(),
        )
        return VideoJobCreateResponse(**result)
    except InsufficientDiskSpaceError as exc:
        return JSONResponse(
            status_code=507,
            content={
                "detail": str(exc),
                "error_code": exc.error_code,
                "preflight": exc.preflight,
            },
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/video/jobs", response_model=VideoJobListResponse)
def api_list_video_jobs(
    status: Optional[str] = Query(default=None),
    limit: int = Query(100, ge=1, le=500),
) -> VideoJobListResponse:
    return VideoJobListResponse(
        **list_video_jobs(status=status, limit=limit, db_path=get_db_path())
    )


@app.get("/api/video/jobs/{job_id}", response_model=VideoJobRecord)
def api_get_video_job(job_id: int) -> VideoJobRecord:
    job = get_video_job(job_id, db_path=get_db_path())
    if job is None:
        raise HTTPException(status_code=404, detail="Video job not found")
    return VideoJobRecord(**job)


@app.post("/api/video/jobs/{job_id}/cancel", response_model=VideoJobRecord)
async def api_cancel_video_job(job_id: int) -> VideoJobRecord:
    try:
        job = await get_video_worker().cancel_job(job_id, db_path=get_db_path())
        return VideoJobRecord(**job)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/video/jobs/{job_id}/rollback", response_model=VideoJobRollbackResponse)
def api_rollback_video_job(job_id: int) -> VideoJobRollbackResponse:
    try:
        result = rollback_video_job(job_id, db_path=get_db_path())
        return VideoJobRollbackResponse(**result)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc



@app.get("/api/video/backups/prefs")
def api_get_video_backup_prefs() -> dict:
    return {"auto_wipe_backup_after_swap": get_auto_wipe_backup_pref()}


@app.put("/api/video/backups/prefs")
def api_set_video_backup_prefs(payload: dict) -> dict:
    return set_auto_wipe_backup_pref(bool(payload.get("auto_wipe_backup_after_swap", False)))


@app.delete("/api/video/backups/purge")
def api_purge_video_backups() -> dict:
    return purge_all_video_backups(db_path=get_db_path())

@app.delete("/api/video/jobs/{job_id}/backup", response_model=VideoJobBackupDeleteResponse)
def api_delete_video_job_backup(job_id: int) -> VideoJobBackupDeleteResponse:
    try:
        result = delete_job_backup(job_id, db_path=get_db_path())
        return VideoJobBackupDeleteResponse(**result)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# Mount built React/Vite SPA static bundle in production container
_static_dir = resolve_static_dir()
if _static_dir.exists() and (_static_dir / "index.html").exists():
    assets_dir = _static_dir / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            return {"detail": "Not Found"}
        candidate = (_static_dir / full_path).resolve()
        try:
            candidate.relative_to(_static_dir.resolve())
            if candidate.is_file():
                return FileResponse(str(candidate))
        except ValueError:
            pass
        return FileResponse(str(_static_dir / "index.html"))
