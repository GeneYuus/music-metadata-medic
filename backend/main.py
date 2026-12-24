from __future__ import annotations

import json
import os
import threading
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .db import db_session, get_db_path, init_db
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
    ProposalKindFilter,
    ProposalListResponse,
    ProposalPatchRequest,
    ProposalRecord,
    ProposalStatusFilter,
    RollbackBatchResponse,
    ScanRunStatus,
    SyncStatusResponse,
    TrackRecord,
)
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
    get_execution_batch,
    list_execution_batches,
    rollback_execution_batch,
)
from .scanner import (
    create_scan_run,
    execute_scan,
    get_mount_statuses,
    is_missing_or_noisy_album_artist,
    normalize_album_key,
    normalize_artist_key,
)
from .sync import get_sync_status, trigger_jellyfin_refresh

_scan_lock = threading.Lock()
_active_scan_id: Optional[int] = None
_db_journal_mode: str = "wal"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _db_journal_mode
    _db_journal_mode = init_db()
    yield


app = FastAPI(
    title="music-curator (Pass 3 — Atomic Writer, Rollback Ledger & Downstream Sync)",
    version="3.0.0-pass3",
    lifespan=lifespan,
)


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
    return HealthResponse(
        status="ok",
        service="music-curator",
        pass_stage="pass-3",
        mode=mode,
        db_mode=_db_journal_mode,
        mounts=mounts,
    )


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
            return execute_approved_batch(
                conn,
                proposal_ids=req.proposal_ids,
                optimize_artwork=req.optimize_artwork,
                mirror_control4=req.mirror_control4,
                relocate_files=req.relocate_files,
            )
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


@app.get("/api/sync/status", response_model=SyncStatusResponse)
def api_sync_status() -> SyncStatusResponse:
    with db_session() as conn:
        return get_sync_status(conn)


@app.post("/api/sync/jellyfin", response_model=JellyfinSyncResponse)
def api_sync_jellyfin() -> JellyfinSyncResponse:
    try:
        return trigger_jellyfin_refresh()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


# Mount built React/Vite SPA static bundle in production container
_static_dir = Path(os.environ.get("MUSIC_CURATOR_STATIC_DIR", "/app/static"))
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
