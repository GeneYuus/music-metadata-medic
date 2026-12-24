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
    service: str = "music-curator"
    pass_stage: str = "pass-3"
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
    relocate_files: bool = True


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
    relocate_files: bool = True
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
    jellyfin_url_host: Optional[str] = None
    control4_mount_present: bool = False
    control4_mount_writable: bool = False
    last_batch_id: Optional[int] = None
    last_batch_at: Optional[str] = None


class JellyfinSyncResponse(BaseModel):
    ok: bool
    status_code: int
    target: str
    library_id: Optional[str] = None
    message: str
    triggered_at: str


