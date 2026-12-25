from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


IssueType = Literal["split_album", "missing_album_artist", "artist_duplicate"]
FilterType = Literal["all", "split_album", "artist_duplicate", "missing_album_artist"]
ScanState = Literal["idle", "running", "completed", "failed"]


class MountStatus(BaseModel):
    label: str
    path: str
    exists: bool
    readable: bool
    writable: bool = False
    read_only_enforced: bool = True


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    service: str = "media-medic"
    app_name: str = "Media Medic"
    short_name: str = "MM"
    pass_stage: str = "mm-pass-1"
    mode: Literal["read-only", "read-write"] = "read-only"
    db_mode: str = "wal"
    mounts: list[MountStatus] = Field(default_factory=list)


class ScanRunStatus(BaseModel):
    id: Optional[int] = None
    status: ScanState = "idle"
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    total_files: int = 0
    scanned_files: int = 0
    current_root: Optional[str] = None
    error_message: Optional[str] = None


class TrackRecord(BaseModel):
    id: int
    path: str
    library_root: str
    folder_path: str
    format: str
    artist: Optional[str] = None
    album_artist: Optional[str] = None
    album: Optional[str] = None
    title: Optional[str] = None
    track_no: Optional[int] = None
    disc_no: Optional[int] = None
    year: Optional[int] = None
    bitrate: Optional[int] = None
    mtime: float
    file_size: int
    issues: list[str] = Field(default_factory=list)


class AlbumBlock(BaseModel):
    album_key: str
    album: str
    album_artist: str
    library_root: str
    folder_path: str
    year: Optional[int] = None
    track_count: int
    formats: list[str] = Field(default_factory=list)
    issue_types: list[IssueType] = Field(default_factory=list)
    issue_reasons: list[str] = Field(default_factory=list)
    distinct_album_artists: list[str] = Field(default_factory=list)
    distinct_artists: list[str] = Field(default_factory=list)
    tracks: list[TrackRecord] = Field(default_factory=list)


class ArtistVariantCount(BaseModel):
    name: str
    track_count: int


class ArtistChannel(BaseModel):
    artist_key: str
    canonical_display: str
    raw_variants: list[ArtistVariantCount] = Field(default_factory=list)
    variant_count: int = 0
    track_count: int = 0
    album_count: int = 0
    split_album_count: int = 0
    missing_album_artist_count: int = 0
    has_duplicate_variants: bool = False
    issue_types: list[IssueType] = Field(default_factory=list)
    albums: list[AlbumBlock] = Field(default_factory=list)


class AuditSummary(BaseModel):
    mode: Literal["read-only", "read-write"] = "read-only"
    total_tracks: int = 0
    total_artists: int = 0
    total_albums: int = 0
    split_albums_count: int = 0
    duplicate_artist_groups_count: int = 0
    duplicate_artist_variants_count: int = 0
    missing_album_artist_count: int = 0
    last_scan_run: Optional[ScanRunStatus] = None
    mounts: list[MountStatus] = Field(default_factory=list)


class AuditArtistsResponse(BaseModel):
    items: list[ArtistChannel] = Field(default_factory=list)
    total: int = 0
    filter: FilterType = "all"
    query: str = ""


class AuditAlbumsResponse(BaseModel):
    items: list[AlbumBlock] = Field(default_factory=list)
    total: int = 0
    filter: FilterType = "all"
    query: str = ""


# ---------------------------------------------------------------------------
# Pass 2 Models — Normalization Proposals, Track Diffs & Canonical Aliases
# ---------------------------------------------------------------------------

ProposalStatus = Literal["pending", "approved", "skipped", "edited", "applied"]
ProposalStatusFilter = Literal["all", "pending", "approved", "skipped", "edited", "applied"]
ProposalKind = Literal["artist_normalization", "album_consolidation"]
ProposalKindFilter = Literal["all", "artist_normalization", "album_consolidation"]


class GenerateProposalsRequest(BaseModel):
    similarity_threshold: float = Field(default=90.0, ge=70.0, le=100.0)
    use_musicbrainz: bool = False
    use_acoustid: bool = False
    preserve_reviewed: bool = True


class ProposalItemRecord(BaseModel):
    id: int
    proposal_id: int
    track_id: Optional[int] = None
    library_root: str
    current_path: str
    proposed_path: str
    current_artist: Optional[str] = None
    proposed_artist: Optional[str] = None
    current_album_artist: Optional[str] = None
    proposed_album_artist: Optional[str] = None
    current_album: Optional[str] = None
    proposed_album: Optional[str] = None
    current_title: Optional[str] = None
    proposed_title: Optional[str] = None
    current_year: Optional[int] = None
    proposed_year: Optional[int] = None
    current_disc_no: Optional[int] = None
    proposed_disc_no: Optional[int] = None
    current_track_no: Optional[int] = None
    proposed_track_no: Optional[int] = None
    changed_fields: list[str] = Field(default_factory=list)


class ProposalRecord(BaseModel):
    id: int
    scan_run_id: Optional[int] = None
    kind: ProposalKind
    entity_key: str
    status: ProposalStatus
    summary: str
    confidence_score: float
    provenance_chips: list[str] = Field(default_factory=list)
    target_album_artist: Optional[str] = None
    target_album: Optional[str] = None
    target_year: Optional[int] = None
    batch_eligible: bool = False
    track_count: int = 0
    folder_count: int = 0
    is_compilation: bool = False
    is_multi_disc: bool = False
    source_variants: list[str] = Field(default_factory=list)
    musicbrainz_release_id: Optional[str] = None
    created_at: str
    updated_at: str
    items: list[ProposalItemRecord] = Field(default_factory=list)


class ProposalCounts(BaseModel):
    all: int = 0
    pending: int = 0
    approved: int = 0
    edited: int = 0
    skipped: int = 0
    applied: int = 0
    batch_eligible_pending: int = 0


class ProposalListResponse(BaseModel):
    items: list[ProposalRecord] = Field(default_factory=list)
    total: int = 0
    status: ProposalStatusFilter = "pending"
    kind: ProposalKindFilter = "all"
    counts: ProposalCounts = Field(default_factory=ProposalCounts)


class GenerateProposalsResponse(BaseModel):
    generated_count: int = 0
    artist_proposals_count: int = 0
    album_proposals_count: int = 0
    musicbrainz_enriched_count: int = 0
    acoustid_enriched_count: int = 0
    external_enrichment_used: bool = False
    counts: ProposalCounts = Field(default_factory=ProposalCounts)


class ProposalPatchRequest(BaseModel):
    status: Optional[ProposalStatus] = None
    target_album_artist: Optional[str] = Field(default=None, max_length=256)
    target_album: Optional[str] = Field(default=None, max_length=256)
    target_year: Optional[int] = Field(default=None, ge=1000, le=2999)
    clear_year: bool = False
    save_alias: bool = True


class BatchApproveRequest(BaseModel):
    proposal_ids: Optional[list[int]] = None
    min_confidence: float = Field(default=95.0, ge=95.0, le=100.0)


class BatchApproveResponse(BaseModel):
    approved_ids: list[int] = Field(default_factory=list)
    approved_count: int = 0
    skipped_ineligible_count: int = 0
    counts: ProposalCounts = Field(default_factory=ProposalCounts)


class AliasCreateRequest(BaseModel):
    canonical_name: str = Field(..., min_length=1, max_length=256)
    alias_name: str = Field(..., min_length=1, max_length=256)
    source: str = Field(default="user", max_length=32)


class AliasUpdateRequest(BaseModel):
    canonical_name: Optional[str] = Field(default=None, min_length=1, max_length=256)
    alias_name: Optional[str] = Field(default=None, min_length=1, max_length=256)


class ArtistAliasEntry(BaseModel):
    id: int
    canonical_artist_id: int
    canonical_name: str
    alias_name: str
    normalized_alias: str
    source: str
    created_at: str


class CanonicalArtistLedgerRow(BaseModel):
    canonical_artist_id: int
    canonical_name: str
    normalized_key: str
    variant_count: int
    aliases: list[ArtistAliasEntry] = Field(default_factory=list)
    updated_at: str


class AliasesResponse(BaseModel):
    items: list[CanonicalArtistLedgerRow] = Field(default_factory=list)
    total_canonical: int = 0
    total_aliases: int = 0


# ---------------------------------------------------------------------------
# Pass 3 Models — Atomic Batch Execution, Rollback Ledger & Downstream Sync
# ---------------------------------------------------------------------------

BatchStatus = Literal[
    "running",
    "completed",
    "completed_with_errors",
    "failed",
    "rolled_back",
]
RollbackItemStatus = Literal[
    "completed",
    "failed",
    "rolled_back",
    "rollback_failed",
]


class ExecuteBatchRequest(BaseModel):
    proposal_ids: Optional[list[int]] = None
    optimize_artwork: bool = True
    mirror_control4: bool = False
    relocate_files: bool = False


class PreflightProposalSummary(BaseModel):
    id: int
    kind: ProposalKind
    status: ProposalStatus
    summary: str
    track_count: int
    move_count: int
    target_album_artist: Optional[str] = None
    target_album: Optional[str] = None
    target_year: Optional[int] = None


class ExecutionPreflightResponse(BaseModel):
    ready_proposals_count: int = 0
    total_tracks: int = 0
    tag_writes_count: int = 0
    file_moves_count: int = 0
    oversized_artwork_count: int = 0
    control4_mirror_candidates: int = 0
    control4_mount_writable: bool = False
    jellyfin_mount_writable: bool = False
    any_mount_writable: bool = False
    proposals: list[PreflightProposalSummary] = Field(default_factory=list)


class RollbackItemRecord(BaseModel):
    id: int
    batch_id: int
    proposal_id: Optional[int] = None
    proposal_item_id: Optional[int] = None
    library_root: str
    is_control4_mirror: bool = False
    original_path: str
    new_path: str
    original_tags: dict = Field(default_factory=dict)
    applied_tags: dict = Field(default_factory=dict)
    artwork_backup_path: Optional[str] = None
    artwork_original_mime: Optional[str] = None
    artwork_original_bytes: int = 0
    artwork_new_bytes: int = 0
    sidecar_moves: list[dict[str, str]] = Field(default_factory=list)
    status: RollbackItemStatus = "completed"
    error_message: Optional[str] = None
    executed_at: str
    rolled_back_at: Optional[str] = None


class ExecutionBatchRecord(BaseModel):
    id: int
    status: BatchStatus
    started_at: str
    completed_at: Optional[str] = None
    rolled_back_at: Optional[str] = None
    optimize_artwork: bool = True
    mirror_control4: bool = False
    relocate_files: bool = False
    total_items: int = 0
    succeeded_items: int = 0
    failed_items: int = 0
    artwork_optimized_count: int = 0
    artwork_bytes_saved: int = 0
    mirrored_items_count: int = 0
    proposal_ids: list[int] = Field(default_factory=list)
    error_message: Optional[str] = None
    items: list[RollbackItemRecord] = Field(default_factory=list)


class ExecutionBatchListResponse(BaseModel):
    items: list[ExecutionBatchRecord] = Field(default_factory=list)
    total: int = 0


class RollbackBatchResponse(BaseModel):
    batch: ExecutionBatchRecord
    restored_items: int = 0
    failed_restorations: int = 0
    restored_artwork_count: int = 0
    restored_sidecars_count: int = 0
    reopened_proposals_count: int = 0


class SyncStatusResponse(BaseModel):
    jellyfin_configured: bool = False
    jellyfin_reachable: bool = False
    jellyfin_url_host: Optional[str] = None
    jellyfin_music_lib_id: Optional[str] = None
    jellyfin_scan_state: str = "Unconfigured"
    jellyfin_scan_progress_pct: Optional[float] = None
    jellyfin_last_refresh_at: Optional[str] = None
    jellyfin_error: Optional[str] = None
    control4_mount_present: bool = False
    control4_mount_writable: bool = False
    control4_smb_path: str = r"\\192.168.10.178\Music"
    control4_dirty: bool = False
    control4_dirty_count: int = 0
    control4_last_dirty_at: Optional[str] = None
    control4_last_ack_at: Optional[str] = None
    last_batch_id: Optional[int] = None
    last_batch_at: Optional[str] = None


class JellyfinSyncResponse(BaseModel):
    ok: bool
    status_code: int
    target: str
    scope: Literal["music", "movies", "tv"] = "music"
    library_id: Optional[str] = None
    message: str
    triggered_at: str


class Control4AckResponse(BaseModel):
    ok: bool = True
    control4_dirty: bool = False
    control4_dirty_count: int = 0
    control4_last_dirty_at: Optional[str] = None
    control4_last_ack_at: Optional[str] = None
    control4_smb_path: str = r"\\192.168.10.178\Music"
    message: str


# ---------------------------------------------------------------------------
# MM Pass 1 Models — System Info, Storage Preflight & Music Folder Sovereignty
# ---------------------------------------------------------------------------

FolderRoleLiteral = Literal[
    "ROOT_CONTAINER",
    "ARTIST_CONTAINER",
    "BOX_SET_ROOT",
    "DISC_SUBFOLDER",
    "ALBUM_ROOT",
    "DUMP_OR_SINGLES_CONTAINER",
]


class RootSpaceInfo(BaseModel):
    path: str
    exists: bool
    readable: bool
    writable: bool
    free_space_gb: Optional[float] = None
    total_space_gb: Optional[float] = None


class BinaryInfo(BaseModel):
    available: bool
    path: Optional[str] = None


class IntegrationStatusInfo(BaseModel):
    configured: bool
    reachable: bool
    url_host: Optional[str] = None
    music_library_id: Optional[str] = None
    status: Literal["connected", "unreachable", "unconfigured"]
    detail: Optional[str] = None


class SystemDefaultsInfo(BaseModel):
    relocate_files: bool = False
    external_enrichment: bool = False
    arr_auto_remux_on_import: bool = False
    min_free_space_multiplier: float = 1.15
    always_use_staging: bool = True
    staging_space_multiplier: float = 2.1
    video_max_concurrency: int = 1
    video_transcode_hw_accel: str = "cpu"


class SystemInfoResponse(BaseModel):
    app_name: str = "Media Medic"
    short_name: str = "MM"
    version: str = "1.0.0-pass1"
    roots: dict[str, RootSpaceInfo] = Field(default_factory=dict)
    free_space_gb: dict[str, Optional[float]] = Field(default_factory=dict)
    defaults: SystemDefaultsInfo = Field(default_factory=SystemDefaultsInfo)
    binaries: dict[str, BinaryInfo] = Field(default_factory=dict)
    integrations: dict[str, IntegrationStatusInfo] = Field(default_factory=dict)


class MusicFolderRecord(BaseModel):
    id: int
    rel_path: str
    abs_path: str
    folder_name: str
    parent_rel_path: Optional[str] = None
    cluster_root_rel_path: Optional[str] = None
    role: FolderRoleLiteral
    parsed_artist: Optional[str] = None
    parsed_album: Optional[str] = None
    parsed_year: Optional[int] = None
    catalog_id: Optional[str] = None
    disc_no: Optional[int] = None
    direct_track_count: int = 0
    total_track_count: int = 0
    disc_count: int = 0
    appledouble_count: int = 0
    cohesion_status: str = "cohesive"
    cohesion_notes: list[str] = Field(default_factory=list)
    scanned_at: str


class MusicScanResponse(BaseModel):
    status: Literal["completed"] = "completed"
    music_root: str
    root_exists: bool
    folders_scanned: int = 0
    tracks_indexed: int = 0
    appledouble_ignored: int = 0
    role_counts: dict[str, int] = Field(default_factory=dict)
    scanned_at: str


class MusicFoldersResponse(BaseModel):
    items: list[MusicFolderRecord] = Field(default_factory=list)
    total: int = 0
    role_filter: str = "ALL"
    query: str = ""
    role_counts: dict[str, int] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# MM Pass 2 Models — Music Anomaly Auditor & Disc/Box-Set Normalization
# ---------------------------------------------------------------------------

DetectorCodeLiteral = Literal[
    "SINGLE_ARTIST_AA_MISMATCH",
    "SPLIT_SINGLE_MISATTRIBUTION",
    "CATALOG_OR_DATE_IN_AA",
    "MULTI_ARTIST_NON_VA_SPLIT",
    "SHATTERED_BOX_SET",
    "CROSS_FOLDER_ALBUM_SPLIT",
    "APPLEDOUBLE_OR_CORRUPT",
    "FOLDER_VS_TAG_DRIFT",
]

AuditSeverityLiteral = Literal["HIGH", "MEDIUM", "LOW"]
AuditFindingStatusLiteral = Literal["open", "dismissed", "resolved"]
DiscModeLiteral = Literal["TAG_ONLY", "MATERIALIZE_DISCS"]


class MusicAuditRunResponse(BaseModel):
    status: Literal["completed"] = "completed"
    audited_at: str
    elapsed_ms: float = 0.0
    total_open: int = 0
    total_dismissed: int = 0
    total_detected: int = 0
    by_code: dict[str, int] = Field(default_factory=dict)
    by_severity: dict[str, int] = Field(default_factory=dict)


class MusicAuditFindingRecord(BaseModel):
    id: int
    fingerprint: Optional[str] = None
    folder_id: Optional[int] = None
    track_id: Optional[int] = None
    folder_rel_path: Optional[str] = None
    detector_code: str
    severity: AuditSeverityLiteral
    status: AuditFindingStatusLiteral
    summary: str
    details: dict = Field(default_factory=dict)
    proposed_diff: dict = Field(default_factory=dict)
    created_at: str
    resolved_at: Optional[str] = None
    dismissed_reason: Optional[str] = None
    dismissed_at: Optional[str] = None


class MusicAuditFindingsCounts(BaseModel):
    by_code: dict[str, int] = Field(default_factory=dict)
    by_severity: dict[str, int] = Field(default_factory=dict)
    by_status: dict[str, int] = Field(default_factory=dict)


class MusicAuditFindingsFilters(BaseModel):
    code: str = "ALL"
    severity: str = "ALL"
    status: str = "open"
    q: str = ""


class MusicAuditFindingsResponse(BaseModel):
    items: list[MusicAuditFindingRecord] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 50
    total_pages: int = 1
    filters: MusicAuditFindingsFilters = Field(default_factory=MusicAuditFindingsFilters)
    counts: MusicAuditFindingsCounts = Field(default_factory=MusicAuditFindingsCounts)


class DismissFindingRequest(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=300)


class SubfolderRenameRecord(BaseModel):
    folder_id: Optional[int] = None
    current_rel_path: str
    proposed_rel_path: str
    current_name: str
    canonical_name: str
    disc_no: int
    status: Literal["READY", "COLLISION"] = "READY"
    warning: Optional[str] = None


class TrackNormalizationRecord(BaseModel):
    track_id: Optional[int] = None
    current_path: str
    proposed_path: str
    filename: str
    current_disc_no: Optional[int] = None
    proposed_disc_no: Optional[int] = None
    proposed_disc_total: Optional[int] = None
    current_track_no: Optional[int] = None
    proposed_track_no: Optional[int] = None
    current_year: Optional[int] = None
    proposed_year: Optional[int] = None
    current_album: Optional[str] = None
    proposed_album: Optional[str] = None
    current_album_artist: Optional[str] = None
    proposed_album_artist: Optional[str] = None
    move_required: bool = False
    status: Literal["READY", "COLLISION"] = "READY"
    warning: Optional[str] = None
    changed_fields: list[str] = Field(default_factory=list)


class DuplicateDiscTrackRecord(BaseModel):
    disc_no: int
    track_no: int
    track_paths: list[str] = Field(default_factory=list)


class ClusterNormalizationRecord(BaseModel):
    cluster_folder_id: Optional[int] = None
    cluster_rel_path: str
    cluster_abs_path: str
    role: str
    mode: DiscModeLiteral = "TAG_ONLY"
    is_flat_multi_disc: bool = False
    disc_total: int = 1
    unified_album: Optional[str] = None
    unified_album_artist: Optional[str] = None
    unified_year: Optional[int] = None
    distinct_years_found: list[int] = Field(default_factory=list)
    year_source: Optional[str] = None
    subfolder_renames: list[SubfolderRenameRecord] = Field(default_factory=list)
    track_ops: list[TrackNormalizationRecord] = Field(default_factory=list)
    duplicate_pairs: list[DuplicateDiscTrackRecord] = Field(default_factory=list)
    collisions: list[str] = Field(default_factory=list)
    empty_legacy_folders_to_remove: list[str] = Field(default_factory=list)
    needs_action: bool = False


class DiscNormalizationSummary(BaseModel):
    mode: DiscModeLiteral = "TAG_ONLY"
    relocate_files: bool = False
    clusters_analyzed: int = 0
    actionable_clusters: int = 0
    legacy_disc_renames: int = 0
    flat_multi_disc_clusters: int = 0
    duplicate_pair_clusters: int = 0
    year_divergence_clusters: int = 0
    collision_warnings: int = 0


class DiscNormalizationPreviewResponse(BaseModel):
    summary: DiscNormalizationSummary = Field(default_factory=DiscNormalizationSummary)
    items: list[ClusterNormalizationRecord] = Field(default_factory=list)
    total: int = 0


# ---------------------------------------------------------------------------
# MM Pass 3 Models — Music Apply Jobs, Atomic Rollback Ledger & Dual Sync
# ---------------------------------------------------------------------------

MusicRollbackBatchStatus = Literal[
    "in_progress",
    "running",
    "completed",
    "completed_with_errors",
    "failed",
    "rolled_back",
]
MusicRollbackItemStatus = Literal[
    "in_progress",
    "completed",
    "skipped",
    "error",
    "rolled_back",
    "rollback_failed",
]


class MusicApplyItemRequest(BaseModel):
    path: Optional[str] = None
    track_id: Optional[int] = None
    finding_id: Optional[int] = None
    proposal_id: Optional[int] = None
    target_path: Optional[str] = None
    tags: dict = Field(default_factory=dict)
    artist: Optional[str] = None
    album_artist: Optional[str] = None
    album: Optional[str] = None
    title: Optional[str] = None
    track_no: Optional[int] = None
    disc_no: Optional[int] = None
    disc_total: Optional[int] = None
    year: Optional[int] = None


class MusicApplyRequest(BaseModel):
    items: Optional[list[MusicApplyItemRequest]] = None
    finding_ids: Optional[list[int]] = None
    proposal_ids: Optional[list[int]] = None
    description: Optional[str] = Field(default=None, max_length=256)
    relocate_files: bool = False
    strip_mb_ids: bool = True
    trigger_jellyfin_refresh: bool = True
    wait: bool = False


class MusicRollbackItemRecord(BaseModel):
    id: int
    batch_id: int
    track_id: Optional[int] = None
    finding_id: Optional[int] = None
    proposal_id: Optional[int] = None
    original_path: str
    new_path: str
    original_tags: dict = Field(default_factory=dict)
    applied_tags: dict = Field(default_factory=dict)
    stripped_mb_ids: dict = Field(default_factory=dict)
    writer_status: str = "ok"
    file_moved: bool = False
    status: MusicRollbackItemStatus = "completed"
    error_message: Optional[str] = None
    executed_at: str
    rolled_back_at: Optional[str] = None


class MusicRollbackBatchRecord(BaseModel):
    batch_id: int
    job_id: Optional[str] = None
    created_at: str
    started_at: str
    completed_at: Optional[str] = None
    rolled_back_at: Optional[str] = None
    description: str = ""
    status: MusicRollbackBatchStatus = "in_progress"
    relocate_files: bool = False
    total_items: int = 0
    processed_items: int = 0
    succeeded_items: int = 0
    skipped_items: int = 0
    failed_items: int = 0
    progress_pct: float = 0.0
    trigger_jellyfin_refresh: bool = True
    jellyfin_refresh_status: Optional[str] = None
    finding_ids: list[int] = Field(default_factory=list)
    proposal_ids: list[int] = Field(default_factory=list)
    error_message: Optional[str] = None
    items: list[MusicRollbackItemRecord] = Field(default_factory=list)


class MusicRollbackListResponse(BaseModel):
    items: list[MusicRollbackBatchRecord] = Field(default_factory=list)
    total: int = 0


class MusicRollbackExecuteResponse(BaseModel):
    batch: MusicRollbackBatchRecord
    restored_items: int = 0
    failed_restorations: int = 0
    restored_moves_count: int = 0
    reopened_findings_count: int = 0
    reopened_proposals_count: int = 0


# ---------------------------------------------------------------------------
# MM Pass 4 Models — Video Compatibility Inspector, Radarr/Sonarr & Foreign-Film Engine
# ---------------------------------------------------------------------------

RokuStatusLiteral = Literal[
    "DIRECT_PLAY_READY",
    "REMUX_AUDIO_ONLY",
    "VIDEO_TRANSCODE_NEEDED",
    "REVIEW_REQUIRED",
]

VideoLibraryLiteral = Literal["movie", "tv"]


class VideoStreamRecord(BaseModel):
    id: Optional[int] = None
    stream_index: int
    codec_type: str
    codec_name: str
    profile: Optional[str] = None
    pix_fmt: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    level: Optional[int] = None
    color_transfer: Optional[str] = None
    color_primaries: Optional[str] = None
    channels: Optional[int] = None
    channel_layout: Optional[str] = None
    bitrate: Optional[int] = None
    language: Optional[str] = None
    title: Optional[str] = None
    is_default: bool = False
    is_forced: bool = False
    is_hearing_impaired: bool = False
    is_commentary: bool = False


class VideoAuditFindingRecord(BaseModel):
    id: Optional[int] = None
    code: str
    severity: str
    summary: str
    recommended_action: str = ""
    status: str = "open"
    created_at: Optional[str] = None


class VideoFileRecord(BaseModel):
    id: int
    file_path: str
    rel_path: str = ""
    library_type: str
    title: str
    year: Optional[int] = None
    size_bytes: int = 0
    duration_sec: Optional[float] = None
    container: Optional[str] = None
    video_codec: Optional[str] = None
    overall_bitrate: Optional[int] = None
    radarr_movie_id: Optional[int] = None
    sonarr_series_id: Optional[int] = None
    sonarr_episode_file_id: Optional[int] = None
    tmdb_id: Optional[int] = None
    tvdb_id: Optional[int] = None
    arr_linked: bool = False
    arr_original_language: Optional[str] = None
    arr_original_title: Optional[str] = None
    origin_lang: str = "und"
    origin_lang_name: str = "Undetermined"
    origin_confidence: float = 0.0
    origin_source: str = "stream_heuristic"
    origin_reasons: list[str] = Field(default_factory=list)
    is_foreign_film: bool = False
    review_required: bool = False
    roku_status: str = "REVIEW_REQUIRED"
    last_probed_at: Optional[str] = None
    probe_error: Optional[str] = None
    streams: list[VideoStreamRecord] = Field(default_factory=list)
    findings: list[VideoAuditFindingRecord] = Field(default_factory=list)


class VideoScanRequest(BaseModel):
    library: Optional[Literal["all", "movie", "tv"]] = "all"
    force_reprobe: bool = False


class VideoScanResponse(BaseModel):
    status: Literal["completed"] = "completed"
    scanned_at: str
    roots_present: dict[str, bool] = Field(default_factory=dict)
    total_scanned: int = 0
    probed_fresh: int = 0
    cache_hits: int = 0
    errors: int = 0
    foreign_count: int = 0
    status_counts: dict[str, int] = Field(default_factory=dict)


class VideoLibraryCounts(BaseModel):
    by_status: dict[str, int] = Field(default_factory=dict)
    by_library: dict[str, int] = Field(default_factory=dict)
    foreign_total: int = 0


class VideoLibraryResponse(BaseModel):
    items: list[VideoFileRecord] = Field(default_factory=list)
    total: int = 0
    counts: VideoLibraryCounts = Field(default_factory=VideoLibraryCounts)


class VideoOriginOverrideRequest(BaseModel):
    origin_lang: str = Field(..., min_length=2, max_length=64)
    default_audio: Optional[Literal["original", "english"]] = None


class ArrWebhookEventRecord(BaseModel):
    id: int
    source: str
    event_type: str
    title: Optional[str] = None
    file_path: Optional[str] = None
    origin_lang: Optional[str] = None
    action_taken: Optional[str] = None
    video_file_id: Optional[int] = None
    status: str = "processed"
    error_message: Optional[str] = None
    received_at: str
    processed_at: Optional[str] = None


class ArrEventsResponse(BaseModel):
    items: list[ArrWebhookEventRecord] = Field(default_factory=list)
    total: int = 0


class ArrSyncServiceSummary(BaseModel):
    configured: bool = False
    reachable: bool = False
    synced_movies: int = 0
    synced_series: int = 0
    synced_episodes: int = 0
    skipped: int = 0
    error: Optional[str] = None


class ArrSyncResponse(BaseModel):
    status: Literal["completed"] = "completed"
    synced_at: str
    radarr: ArrSyncServiceSummary = Field(default_factory=ArrSyncServiceSummary)
    sonarr: ArrSyncServiceSummary = Field(default_factory=ArrSyncServiceSummary)


# ---------------------------------------------------------------------------
# MM Pass 5 Models — Video Remux & Conversion Worker, Staging Swap & Rollback
# ---------------------------------------------------------------------------

VideoJobStatusLiteral = Literal[
    "queued",
    "running",
    "completed",
    "failed",
    "cancelled",
    "rolled_back",
]
VideoJobStageLiteral = Literal[
    "queued",
    "remuxing",
    "verifying",
    "swapping",
    "notifying",
    "done",
    "failed",
    "cancelled",
    "rolled_back",
]
HwAccelLiteral = Literal["cpu", "nvenc", "qsv"]


class VideoJobCreateRequest(BaseModel):
    video_file_ids: list[int] = Field(default_factory=list)
    video_file_id: Optional[int] = None
    allow_video_transcode: bool = False
    hw_accel: Optional[HwAccelLiteral] = None
    keep_lossless: Optional[bool] = None
    foreign_default_audio: Optional[Literal["original", "english"]] = None

    def resolved_ids(self) -> list[int]:
        ids = list(self.video_file_ids)
        if self.video_file_id is not None and self.video_file_id not in ids:
            ids.append(self.video_file_id)
        return ids


class VideoJobRecord(BaseModel):
    id: int
    video_file_id: int
    video_title: Optional[str] = None
    library_type: Optional[str] = None
    origin_lang: Optional[str] = None
    is_foreign_film: bool = False
    job_type: str = "remux_audio"
    status: str = "queued"
    stage: str = "queued"
    source_path: Optional[str] = None
    target_output_path: Optional[str] = None
    staging_temp_path: Optional[str] = None
    backup_path: Optional[str] = None
    backup_size_bytes: Optional[int] = None
    backup_deleted_at: Optional[str] = None
    backup_exists: bool = False
    used_staging: bool = True
    allow_video_transcode: bool = False
    hw_accel: str = "cpu"
    keep_lossless: bool = False
    foreign_default_audio: Optional[str] = None
    progress_pct: float = 0.0
    fps: Optional[float] = None
    speed: Optional[str] = None
    eta_sec: Optional[float] = None
    eta_seconds: Optional[float] = None
    total_size_bytes: Optional[int] = None
    output_size_bytes: Optional[int] = None
    jellyfin_notified: bool = False
    arr_notified: bool = False
    notify_details: dict = Field(default_factory=dict)
    error_message: Optional[str] = None
    ffmpeg_cmd: list[str] = Field(default_factory=list)
    plan: dict = Field(default_factory=dict)
    created_at: str
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    rolled_back_at: Optional[str] = None
    can_cancel: bool = False
    can_rollback: bool = False
    can_delete_backup: bool = False


class VideoJobCreateResponse(BaseModel):
    enqueued: int = 0
    jobs: list[VideoJobRecord] = Field(default_factory=list)
    skipped: list[dict] = Field(default_factory=list)


class VideoJobListResponse(BaseModel):
    items: list[VideoJobRecord] = Field(default_factory=list)
    total: int = 0
    counts: dict[str, int] = Field(default_factory=dict)


class VideoJobRollbackResponse(BaseModel):
    ok: bool = True
    job: VideoJobRecord
    restored_path: str
    restored_size_bytes: int = 0
    notifications: dict = Field(default_factory=dict)


class VideoJobBackupDeleteResponse(BaseModel):
    ok: bool = True
    job_id: int
    reclaimed_bytes: int = 0
    deleted_at: str






