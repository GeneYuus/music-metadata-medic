export type IssueType = 'split_album' | 'missing_album_artist' | 'artist_duplicate';
export type FilterType = 'all' | IssueType;
export type ScanState = 'idle' | 'running' | 'completed' | 'failed';

export interface MountStatus {
  label: string;
  path: string;
  exists: boolean;
  readable: boolean;
  writable?: boolean;
  read_only_enforced: boolean;
}

export interface HealthResponse {
  status: 'ok';
  service: string;
  pass_stage: string;
  mode: 'read-only' | 'read-write';
  db_mode: string;
  mounts: MountStatus[];
}

export interface ScanRunStatus {
  id: number | null;
  status: ScanState;
  started_at: string | null;
  completed_at: string | null;
  total_files: number;
  scanned_files: number;
  current_root: string | null;
  error_message: string | null;
}

export interface TrackRecord {
  id: number;
  path: string;
  library_root: string;
  folder_path: string;
  format: string;
  artist: string | null;
  album_artist: string | null;
  album: string | null;
  title: string | null;
  track_no: number | null;
  disc_no: number | null;
  year: number | null;
  bitrate: number | null;
  mtime: number;
  file_size: number;
  issues: string[];
}

export interface AlbumBlock {
  album_key: string;
  album: string;
  album_artist: string;
  library_root: string;
  folder_path: string;
  year: number | null;
  track_count: number;
  formats: string[];
  issue_types: IssueType[];
  issue_reasons: string[];
  distinct_album_artists: string[];
  distinct_artists: string[];
  tracks: TrackRecord[];
}

export interface ArtistVariantCount {
  name: string;
  track_count: number;
}

export interface ArtistChannel {
  artist_key: string;
  canonical_display: string;
  raw_variants: ArtistVariantCount[];
  variant_count: number;
  track_count: number;
  album_count: number;
  split_album_count: number;
  missing_album_artist_count: number;
  has_duplicate_variants: boolean;
  issue_types: IssueType[];
  albums: AlbumBlock[];
}

export interface AuditSummary {
  mode: 'read-only' | 'read-write';
  total_tracks: number;
  total_artists: number;
  total_albums: number;
  split_albums_count: number;
  duplicate_artist_groups_count: number;
  duplicate_artist_variants_count: number;
  missing_album_artist_count: number;
  last_scan_run: ScanRunStatus | null;
  mounts: MountStatus[];
}

export interface AuditArtistsResponse {
  items: ArtistChannel[];
  total: number;
  filter: FilterType;
  query: string;
}

export interface AuditAlbumsResponse {
  items: AlbumBlock[];
  total: number;
  filter: FilterType;
  query: string;
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    headers: {Accept: 'application/json', ...(init?.headers || {})},
    ...init,
  });
  if (!response.ok) {
    let detail = `Request failed (${response.status}): ${url}`;
    try {
      const errBody = (await response.json()) as {detail?: string};
      if (typeof errBody?.detail === 'string' && errBody.detail.trim()) {
        detail = errBody.detail;
      }
    } catch {
      // keep fallback detail
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

export function fetchHealth(): Promise<HealthResponse> {
  return fetchJson<HealthResponse>('/api/health');
}

export function triggerScan(): Promise<ScanRunStatus> {
  return fetchJson<ScanRunStatus>('/api/scan', {method: 'POST'});
}

export function fetchScanStatus(): Promise<ScanRunStatus> {
  return fetchJson<ScanRunStatus>('/api/scan/status');
}

export function fetchAuditSummary(): Promise<AuditSummary> {
  return fetchJson<AuditSummary>('/api/audit/summary');
}

export function fetchAuditArtists(
  filter: FilterType,
  query: string,
): Promise<AuditArtistsResponse> {
  const params = new URLSearchParams({filter, q: query});
  return fetchJson<AuditArtistsResponse>(`/api/audit/artists?${params.toString()}`);
}

export function fetchAuditAlbums(
  filter: FilterType,
  query: string,
): Promise<AuditAlbumsResponse> {
  const params = new URLSearchParams({filter, q: query});
  return fetchJson<AuditAlbumsResponse>(`/api/audit/albums?${params.toString()}`);
}

// ---------------------------------------------------------------------------
// Pass 2 API — Proposals, Diff Triage & Canonical Artist Aliases
// ---------------------------------------------------------------------------

export type ProposalStatus = 'pending' | 'approved' | 'skipped' | 'edited' | 'applied';
export type ProposalStatusFilter = 'all' | ProposalStatus;
export type ProposalKind = 'artist_normalization' | 'album_consolidation';
export type ProposalKindFilter = 'all' | ProposalKind;

export interface ProposalItemRecord {
  id: number;
  proposal_id: number;
  track_id: number | null;
  library_root: string;
  current_path: string;
  proposed_path: string;
  current_artist: string | null;
  proposed_artist: string | null;
  current_album_artist: string | null;
  proposed_album_artist: string | null;
  current_album: string | null;
  proposed_album: string | null;
  current_title: string | null;
  proposed_title: string | null;
  current_year: number | null;
  proposed_year: number | null;
  current_disc_no: number | null;
  proposed_disc_no: number | null;
  current_track_no: number | null;
  proposed_track_no: number | null;
  changed_fields: string[];
}

export interface ProposalRecord {
  id: number;
  scan_run_id: number | null;
  kind: ProposalKind;
  entity_key: string;
  status: ProposalStatus;
  summary: string;
  confidence_score: number;
  provenance_chips: string[];
  target_album_artist: string | null;
  target_album: string | null;
  target_year: number | null;
  batch_eligible: boolean;
  track_count: number;
  folder_count: number;
  is_compilation: boolean;
  is_multi_disc: boolean;
  source_variants: string[];
  musicbrainz_release_id: string | null;
  created_at: string;
  updated_at: string;
  items: ProposalItemRecord[];
}

export interface ProposalCounts {
  all: number;
  pending: number;
  approved: number;
  edited: number;
  skipped: number;
  applied?: number;
  batch_eligible_pending: number;
}

export interface ProposalListResponse {
  items: ProposalRecord[];
  total: number;
  status: ProposalStatusFilter;
  kind: ProposalKindFilter;
  counts: ProposalCounts;
}

export interface GenerateProposalsPayload {
  similarity_threshold?: number;
  use_musicbrainz?: boolean;
  use_acoustid?: boolean;
  preserve_reviewed?: boolean;
}

export interface GenerateProposalsResponse {
  generated_count: number;
  artist_proposals_count: number;
  album_proposals_count: number;
  musicbrainz_enriched_count: number;
  acoustid_enriched_count: number;
  external_enrichment_used: boolean;
  counts: ProposalCounts;
}

export interface ProposalPatchPayload {
  status?: ProposalStatus;
  target_album_artist?: string;
  target_album?: string;
  target_year?: number;
  clear_year?: boolean;
  save_alias?: boolean;
}

export interface BatchApproveResponse {
  approved_ids: number[];
  approved_count: number;
  skipped_ineligible_count: number;
  counts: ProposalCounts;
}

export interface ArtistAliasEntry {
  id: number;
  canonical_artist_id: number;
  canonical_name: string;
  alias_name: string;
  normalized_alias: string;
  source: string;
  created_at: string;
}

export interface CanonicalArtistLedgerRow {
  canonical_artist_id: number;
  canonical_name: string;
  normalized_key: string;
  variant_count: number;
  aliases: ArtistAliasEntry[];
  updated_at: string;
}

export interface AliasesResponse {
  items: CanonicalArtistLedgerRow[];
  total_canonical: number;
  total_aliases: number;
}

export function generateProposals(
  payload: GenerateProposalsPayload = {},
): Promise<GenerateProposalsResponse> {
  return fetchJson<GenerateProposalsResponse>('/api/proposals/generate', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload),
  });
}

export function fetchProposals(
  status: ProposalStatusFilter = 'pending',
  kind: ProposalKindFilter = 'all',
  query = '',
): Promise<ProposalListResponse> {
  const params = new URLSearchParams({status, kind, q: query});
  return fetchJson<ProposalListResponse>(`/api/proposals?${params.toString()}`);
}

export function patchProposal(
  proposalId: number,
  payload: ProposalPatchPayload,
): Promise<ProposalRecord> {
  return fetchJson<ProposalRecord>(`/api/proposals/${proposalId}`, {
    method: 'PATCH',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload),
  });
}

export function batchApproveProposals(
  proposalIds?: number[],
  minConfidence = 95,
): Promise<BatchApproveResponse> {
  return fetchJson<BatchApproveResponse>('/api/proposals/batch-approve', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({
      ...(proposalIds ? {proposal_ids: proposalIds} : {}),
      min_confidence: minConfidence,
    }),
  });
}

export function fetchAliases(query = ''): Promise<AliasesResponse> {
  const params = new URLSearchParams({q: query});
  return fetchJson<AliasesResponse>(`/api/aliases?${params.toString()}`);
}

export function createAlias(
  canonical_name: string,
  alias_name: string,
  source = 'user',
): Promise<ArtistAliasEntry> {
  return fetchJson<ArtistAliasEntry>('/api/aliases', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({canonical_name, alias_name, source}),
  });
}

export function updateAlias(
  aliasId: number,
  payload: {canonical_name?: string; alias_name?: string},
): Promise<ArtistAliasEntry> {
  return fetchJson<ArtistAliasEntry>(`/api/aliases/${aliasId}`, {
    method: 'PATCH',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload),
  });
}

export function deleteAlias(aliasId: number): Promise<{deleted: boolean}> {
  return fetchJson<{deleted: boolean}>(`/api/aliases/${aliasId}`, {
    method: 'DELETE',
  });
}

// ---------------------------------------------------------------------------
// Pass 3 API — Batch Execution, Rollback Ledger & Downstream Sync
// ---------------------------------------------------------------------------

export type BatchStatus =
  | 'running'
  | 'completed'
  | 'completed_with_errors'
  | 'failed'
  | 'rolled_back';

export type RollbackItemStatus =
  | 'completed'
  | 'failed'
  | 'rolled_back'
  | 'rollback_failed';

export interface PreflightProposalSummary {
  id: number;
  kind: ProposalKind;
  status: ProposalStatus;
  summary: string;
  track_count: number;
  move_count: number;
  target_album_artist: string | null;
  target_album: string | null;
  target_year: number | null;
}

export interface ExecutionPreflightResponse {
  ready_proposals_count: number;
  total_tracks: number;
  tag_writes_count: number;
  file_moves_count: number;
  oversized_artwork_count: number;
  control4_mirror_candidates: number;
  control4_mount_writable: boolean;
  jellyfin_mount_writable: boolean;
  any_mount_writable: boolean;
  proposals: PreflightProposalSummary[];
}

export interface ExecuteBatchPayload {
  proposal_ids?: number[];
  optimize_artwork: boolean;
  mirror_control4: boolean;
  relocate_files: boolean;
}

export interface RollbackItemRecord {
  id: number;
  batch_id: number;
  proposal_id: number | null;
  proposal_item_id: number | null;
  library_root: string;
  is_control4_mirror: boolean;
  original_path: string;
  new_path: string;
  original_tags: Record<string, unknown>;
  applied_tags: Record<string, unknown>;
  artwork_backup_path: string | null;
  artwork_original_mime: string | null;
  artwork_original_bytes: number;
  artwork_new_bytes: number;
  sidecar_moves: Array<{from: string; to: string}>;
  status: RollbackItemStatus;
  error_message: string | null;
  executed_at: string;
  rolled_back_at: string | null;
}

export interface ExecutionBatchRecord {
  id: number;
  status: BatchStatus;
  started_at: string;
  completed_at: string | null;
  rolled_back_at: string | null;
  optimize_artwork: boolean;
  mirror_control4: boolean;
  relocate_files: boolean;
  total_items: number;
  succeeded_items: number;
  failed_items: number;
  artwork_optimized_count: number;
  artwork_bytes_saved: number;
  mirrored_items_count: number;
  proposal_ids: number[];
  error_message: string | null;
  items: RollbackItemRecord[];
}

export interface ExecutionBatchListResponse {
  items: ExecutionBatchRecord[];
  total: number;
}

export interface RollbackBatchResponse {
  batch: ExecutionBatchRecord;
  restored_items: number;
  failed_restorations: number;
  restored_artwork_count: number;
  restored_sidecars_count: number;
  reopened_proposals_count: number;
}

export interface SyncStatusResponse {
  jellyfin_configured: boolean;
  jellyfin_url_host: string | null;
  control4_mount_present: boolean;
  control4_mount_writable: boolean;
  control4_dirty?: boolean;
  control4_dirty_count?: number;
  control4_last_dirty_at?: string | null;
  control4_last_scanned_at?: string | null;
  jellyfin_scan_state?: string | null;
  jellyfin_scan_progress_pct?: number | null;
  jellyfin_last_refresh_at?: string | null;
  last_batch_id: number | null;
  last_batch_at: string | null;
}

export interface JellyfinSyncResponse {
  ok: boolean;
  status_code: number;
  target: string;
  library_id: string | null;
  message: string;
  triggered_at: string;
}

export function fetchBatchPreflight(): Promise<ExecutionPreflightResponse> {
  return fetchJson<ExecutionPreflightResponse>('/api/batches/preflight');
}

export function executeBatch(
  payload: ExecuteBatchPayload,
): Promise<ExecutionBatchRecord> {
  return fetchJson<ExecutionBatchRecord>('/api/batches/execute', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload),
  });
}

export function fetchBatches(): Promise<ExecutionBatchListResponse> {
  return fetchJson<ExecutionBatchListResponse>('/api/batches');
}

export function fetchBatchDetail(batchId: number): Promise<ExecutionBatchRecord> {
  return fetchJson<ExecutionBatchRecord>(`/api/batches/${batchId}`);
}

export function rollbackBatch(batchId: number): Promise<RollbackBatchResponse> {
  return fetchJson<RollbackBatchResponse>(`/api/batches/${batchId}/rollback`, {
    method: 'POST',
  });
}

export function fetchSyncStatus(): Promise<SyncStatusResponse> {
  return fetchJson<SyncStatusResponse>('/api/sync/status');
}

export function triggerJellyfinSync(): Promise<JellyfinSyncResponse> {
  return fetchJson<JellyfinSyncResponse>('/api/sync/jellyfin', {
    method: 'POST',
  });
}

// ---------------------------------------------------------------------------
// MM Pass 1 API — System Info, Storage Preflight & Music Folder Sovereignty
// ---------------------------------------------------------------------------

export type FolderRole =
  | 'ROOT_CONTAINER'
  | 'ARTIST_CONTAINER'
  | 'BOX_SET_ROOT'
  | 'DISC_SUBFOLDER'
  | 'ALBUM_ROOT'
  | 'DUMP_OR_SINGLES_CONTAINER';

export type FolderRoleFilter = 'ALL' | FolderRole;

export interface RootSpaceInfo {
  path: string;
  exists: boolean;
  readable: boolean;
  writable: boolean;
  free_space_gb: number | null;
  total_space_gb: number | null;
}

export interface BinaryInfo {
  available: boolean;
  path: string | null;
}

export interface IntegrationStatusInfo {
  configured: boolean;
  reachable: boolean;
  url_host: string | null;
  music_library_id?: string | null;
  status: 'connected' | 'unreachable' | 'unconfigured';
  detail: string | null;
}

export interface SystemInfoResponse {
  app_name: string;
  short_name: string;
  version: string;
  roots: {
    music: RootSpaceInfo;
    movies: RootSpaceInfo;
    tv: RootSpaceInfo;
    staging: RootSpaceInfo;
  };
  free_space_gb: {
    music: number | null;
    movies: number | null;
    tv: number | null;
    staging: number | null;
  };
  defaults: {
    relocate_files: boolean;
    external_enrichment: boolean;
    arr_auto_remux_on_import: boolean;
    min_free_space_multiplier: number;
  };
  binaries: {
    ffmpeg: BinaryInfo;
    ffprobe: BinaryInfo;
  };
  integrations: {
    jellyfin: IntegrationStatusInfo;
    radarr: IntegrationStatusInfo;
    sonarr: IntegrationStatusInfo;
  };
}

export interface MusicFolderRecord {
  id: number;
  rel_path: string;
  abs_path: string;
  folder_name: string;
  parent_rel_path: string | null;
  cluster_root_rel_path: string | null;
  role: FolderRole;
  parsed_artist: string | null;
  parsed_album: string | null;
  parsed_year: number | null;
  catalog_id: string | null;
  disc_no: number | null;
  direct_track_count: number;
  total_track_count: number;
  disc_count: number;
  appledouble_count: number;
  cohesion_status: string;
  cohesion_notes: string[];
  scanned_at: string;
}

export interface MusicScanResponse {
  status: 'completed';
  music_root: string;
  root_exists: boolean;
  folders_scanned: number;
  tracks_indexed: number;
  appledouble_ignored: number;
  role_counts: Record<string, number>;
  scanned_at: string;
}

export interface MusicFoldersResponse {
  items: MusicFolderRecord[];
  total: number;
  role_filter: string;
  query: string;
  role_counts: Record<string, number>;
}

export function fetchSystemInfo(): Promise<SystemInfoResponse> {
  return fetchJson<SystemInfoResponse>('/api/system/info');
}

export function triggerMusicSovereigntyScan(): Promise<MusicScanResponse> {
  return fetchJson<MusicScanResponse>('/api/music/scan', {method: 'POST'});
}

export function fetchMusicFolders(
  role: FolderRoleFilter = 'ALL',
  query = '',
): Promise<MusicFoldersResponse> {
  const params = new URLSearchParams();
  if (role && role !== 'ALL') params.set('role', role);
  if (query.trim()) params.set('q', query.trim());
  const qs = params.toString();
  return fetchJson<MusicFoldersResponse>(
    qs ? `/api/music/folders?${qs}` : '/api/music/folders',
  );
}

// ---------------------------------------------------------------------------
// MM Pass 2 API — Music Anomaly Auditor & Disc/Box-Set Normalization
// ---------------------------------------------------------------------------

export type DetectorCode =
  | 'SINGLE_ARTIST_AA_MISMATCH'
  | 'SPLIT_SINGLE_MISATTRIBUTION'
  | 'CATALOG_OR_DATE_IN_AA'
  | 'MULTI_ARTIST_NON_VA_SPLIT'
  | 'SHATTERED_BOX_SET'
  | 'CROSS_FOLDER_ALBUM_SPLIT'
  | 'APPLEDOUBLE_OR_CORRUPT'
  | 'FOLDER_VS_TAG_DRIFT';

export type DetectorCodeFilter = 'ALL' | DetectorCode;
export type AuditSeverity = 'HIGH' | 'MEDIUM' | 'LOW';
export type AuditSeverityFilter = 'ALL' | AuditSeverity;
export type AuditFindingStatus = 'open' | 'dismissed' | 'resolved';
export type AuditFindingStatusFilter = 'open' | 'dismissed' | 'all';
export type DiscResolutionMode = 'TAG_ONLY' | 'MATERIALIZE_DISCS';

export interface MusicAuditRunResponse {
  status: 'completed';
  audited_at: string;
  elapsed_ms: number;
  total_open: number;
  total_dismissed: number;
  total_detected: number;
  by_code: Record<string, number>;
  by_severity: Record<string, number>;
}

export interface MusicAuditFindingRecord {
  id: number;
  fingerprint: string | null;
  folder_id: number | null;
  track_id: number | null;
  folder_rel_path: string | null;
  detector_code: DetectorCode;
  severity: AuditSeverity;
  status: AuditFindingStatus;
  summary: string;
  details: Record<string, unknown>;
  proposed_diff: Record<string, unknown>;
  created_at: string;
  resolved_at: string | null;
  dismissed_reason: string | null;
  dismissed_at: string | null;
}

export interface MusicAuditFindingsResponse {
  items: MusicAuditFindingRecord[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
  filters: {
    code: string;
    severity: string;
    status: string;
    q: string;
  };
  counts: {
    by_code: Record<string, number>;
    by_severity: Record<string, number>;
    by_status: Record<string, number>;
  };
}

export interface SubfolderRenameRecord {
  folder_id: number | null;
  current_rel_path: string;
  proposed_rel_path: string;
  current_name: string;
  canonical_name: string;
  disc_no: number;
  status: 'READY' | 'COLLISION';
  warning: string | null;
}

export interface TrackNormalizationRecord {
  track_id: number | null;
  current_path: string;
  proposed_path: string;
  filename: string;
  current_disc_no: number | null;
  proposed_disc_no: number | null;
  proposed_disc_total: number | null;
  current_track_no: number | null;
  proposed_track_no: number | null;
  current_year: number | null;
  proposed_year: number | null;
  current_album: string | null;
  proposed_album: string | null;
  current_album_artist: string | null;
  proposed_album_artist: string | null;
  move_required: boolean;
  status: 'READY' | 'COLLISION';
  warning: string | null;
  changed_fields: string[];
}

export interface DuplicateDiscTrackRecord {
  disc_no: number;
  track_no: number;
  track_paths: string[];
}

export interface ClusterNormalizationRecord {
  cluster_folder_id: number | null;
  cluster_rel_path: string;
  cluster_abs_path: string;
  role: string;
  mode: DiscResolutionMode;
  is_flat_multi_disc: boolean;
  disc_total: number;
  unified_album: string | null;
  unified_album_artist: string | null;
  unified_year: number | null;
  distinct_years_found: number[];
  year_source: string | null;
  subfolder_renames: SubfolderRenameRecord[];
  track_ops: TrackNormalizationRecord[];
  duplicate_pairs: DuplicateDiscTrackRecord[];
  collisions: string[];
  empty_legacy_folders_to_remove: string[];
  needs_action: boolean;
}

export interface DiscNormalizationPreviewResponse {
  summary: {
    mode: DiscResolutionMode;
    relocate_files: boolean;
    clusters_analyzed: number;
    actionable_clusters: number;
    legacy_disc_renames: number;
    flat_multi_disc_clusters: number;
    duplicate_pair_clusters: number;
    year_divergence_clusters: number;
    collision_warnings: number;
  };
  items: ClusterNormalizationRecord[];
  total: number;
}

export function runMusicAudit(): Promise<MusicAuditRunResponse> {
  return fetchJson<MusicAuditRunResponse>('/api/music/audit/run', {method: 'POST'});
}

export function fetchMusicAuditFindings(options: {
  code?: DetectorCodeFilter;
  severity?: AuditSeverityFilter;
  status?: AuditFindingStatusFilter;
  q?: string;
  page?: number;
  pageSize?: number;
} = {}): Promise<MusicAuditFindingsResponse> {
  const params = new URLSearchParams();
  if (options.code && options.code !== 'ALL') params.set('code', options.code);
  if (options.severity && options.severity !== 'ALL') params.set('severity', options.severity);
  params.set('status', options.status || 'open');
  if (options.q?.trim()) params.set('q', options.q.trim());
  params.set('page', String(options.page || 1));
  params.set('page_size', String(options.pageSize || 50));
  return fetchJson<MusicAuditFindingsResponse>(`/api/music/audit/findings?${params.toString()}`);
}

export function dismissMusicAuditFinding(
  findingId: number,
  reason?: string,
): Promise<MusicAuditFindingRecord> {
  return fetchJson<MusicAuditFindingRecord>(`/api/music/audit/findings/${findingId}/dismiss`, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(reason ? {reason} : {}),
  });
}

export function reopenMusicAuditFinding(
  findingId: number,
): Promise<MusicAuditFindingRecord> {
  return fetchJson<MusicAuditFindingRecord>(`/api/music/audit/findings/${findingId}/reopen`, {
    method: 'POST',
  });
}

export function fetchDiscNormalizationPreview(
  mode: DiscResolutionMode = 'TAG_ONLY',
  onlyActionable = true,
): Promise<DiscNormalizationPreviewResponse> {
  const params = new URLSearchParams({
    mode,
    only_actionable: onlyActionable ? 'true' : 'false',
  });
  return fetchJson<DiscNormalizationPreviewResponse>(
    `/api/music/disc-normalization/preview?${params.toString()}`,
  );
}

// ---------------------------------------------------------------------------
// MM Pass 3 API — Music Apply, Rollback History, Jellyfin Scopes & Control4 SMB
// ---------------------------------------------------------------------------

export interface MusicApplyResponse {
  batch_id: number;
  job_id?: string | null;
  status: string;
  total_items: number;
  processed_items?: number;
  succeeded_items?: number;
  failed_items?: number;
  skipped_items?: number;
}

export interface MusicRollbackBatchRecord {
  id: number;
  job_id?: string | null;
  description?: string | null;
  status: string;
  total_items: number;
  processed_items?: number;
  succeeded_items: number;
  failed_items: number;
  skipped_items?: number;
  created_at?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
  rolled_back_at?: string | null;
  jellyfin_refresh_status?: string | null;
}

export interface MusicRollbackListResponse {
  items: MusicRollbackBatchRecord[];
  total: number;
}

export interface MusicRollbackExecuteResponse {
  ok?: boolean;
  batch: MusicRollbackBatchRecord;
  restored_items: number;
  failed_restorations?: number;
}

export interface Control4AckResponse {
  ok?: boolean;
  control4_dirty: boolean;
  control4_dirty_count: number;
  marked_scanned_at?: string | null;
}

export function applyMusicFindings(payload: {
  finding_ids?: number[];
  proposal_ids?: number[];
  trigger_jellyfin_refresh?: boolean;
  strip_mb_ids?: boolean;
}): Promise<MusicApplyResponse> {
  return fetchJson<MusicApplyResponse>('/api/music/apply', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload),
  });
}

export function fetchMusicRollbackBatches(limit = 50): Promise<MusicRollbackListResponse> {
  return fetchJson<MusicRollbackListResponse>(`/api/music/rollback?limit=${limit}`);
}

export function rollbackMusicBatch(batchId: number): Promise<MusicRollbackExecuteResponse> {
  return fetchJson<MusicRollbackExecuteResponse>(`/api/music/rollback/${batchId}`, {
    method: 'POST',
  });
}

export function triggerJellyfinRefreshScope(
  scope: 'music' | 'video' | 'all' = 'music',
): Promise<JellyfinSyncResponse> {
  return fetchJson<JellyfinSyncResponse>(`/api/sync/jellyfin/refresh?scope=${scope}`, {
    method: 'POST',
  });
}

export function markControl4Scanned(): Promise<Control4AckResponse> {
  return fetchJson<Control4AckResponse>('/api/sync/control4/mark-scanned', {
    method: 'POST',
  });
}

// ---------------------------------------------------------------------------
// MM Pass 4 & 5 API — Movies & TV Roku Inspector, Stream Planner, Arr & Jobs
// ---------------------------------------------------------------------------

export type RokuStatus =
  | 'DIRECT_PLAY_READY'
  | 'REMUX_AUDIO_ONLY'
  | 'VIDEO_TRANSCODE_NEEDED'
  | 'REVIEW_REQUIRED';

export interface VideoStreamRecord {
  stream_index: number;
  codec_type: 'video' | 'audio' | 'subtitle';
  codec_name: string;
  profile: string | null;
  pix_fmt: string | null;
  width: number | null;
  height: number | null;
  level: number | null;
  color_transfer: string | null;
  color_primaries: string | null;
  channels: number | null;
  channel_layout: string | null;
  bitrate: number | null;
  language: string | null;
  title: string | null;
  is_default: boolean;
  is_forced: boolean;
  is_hearing_impaired: boolean;
  is_commentary: boolean;
}

export interface VideoFindingRecord {
  code: string;
  severity: 'HIGH' | 'MEDIUM' | 'LOW';
  summary: string;
  recommended_action: string;
  status: string;
  created_at?: string;
}

export interface VideoFileRecord {
  id: number;
  file_path: string;
  rel_path: string;
  library_type: 'movie' | 'tv';
  source?: 'library' | 'intake';
  title: string;
  year: number | null;
  size_bytes: number;
  duration_sec: number | null;
  container: string | null;
  video_codec: string | null;
  overall_bitrate: number | null;
  radarr_movie_id: number | null;
  sonarr_series_id: number | null;
  tmdb_id: number | null;
  tvdb_id: number | null;
  arr_linked: boolean;
  arr_original_language: string | null;
  arr_original_title: string | null;
  origin_lang: string;
  origin_lang_name: string;
  origin_confidence: number;
  origin_source: string;
  origin_reasons: string[];
  is_foreign_film: boolean;
  review_required: boolean;
  roku_status: RokuStatus;
  user_default_audio: 'original' | 'english' | null;
  last_probed_at: string | null;
  probe_error: string | null;
  streams: VideoStreamRecord[];
  findings: VideoFindingRecord[];
}

export interface VideoLibraryResponse {
  items: VideoFileRecord[];
  total: number;
  counts: {
    by_status: Record<string, number>;
    by_library: Record<string, number>;
    foreign_total: number;
  };
}

export interface VideoScanResponse {
  status: string;
  scanned_at: string;
  total_scanned: number;
  probed_fresh: number;
  cache_hits: number;
  errors: number;
  foreign_count: number;
  status_counts: Record<string, number>;
}

export interface PlannedOutputStream {
  role: string;
  action: 'copy' | 'encode' | 'drop';
  source_stream_index?: number | null;
  codec?: string;
  channels?: number | null;
  language?: string | null;
  title?: string | null;
  is_default?: boolean;
  is_forced?: boolean;
  reason?: string;
}

export interface VideoPlanResponse {
  video?: VideoFileRecord;
  roku_status: RokuStatus;
  action_needed?: boolean;
  video_transcode_needed?: boolean;
  keep_lossless?: boolean;
  foreign_default_audio?: 'original' | 'english';
  origin?: {
    origin_lang: string;
    origin_lang_name?: string;
    origin_confidence: number;
    origin_source: string;
    is_foreign_film: boolean;
    review_required: boolean;
    reasons?: string[];
  };
  video_plan?: {
    action: 'copy' | 'transcode';
    source_codec?: string;
    target_codec?: string;
    reason?: string;
  };
  audio_plan?: PlannedOutputStream[];
  subtitle_plan?: PlannedOutputStream[];
  dropped_streams?: Array<{
    stream_index: number;
    codec_type: string;
    codec_name: string;
    language?: string | null;
    reason?: string;
  }>;
  summary_before_after?: {
    before_audio?: string;
    after_audio?: string;
    video?: string;
  };
  disk_preflight?: {
    source_size_bytes?: number;
    estimated_output_bytes?: number;
    required_free_bytes?: number;
    required_free_gb?: number;
    available_free_gb?: number | null;
    always_use_staging?: boolean;
    staging_root?: string;
    use_staging_swap?: boolean;
    sufficient_space?: boolean;
    reason?: string;
  };
  findings?: VideoFindingRecord[];
}

export interface ArrSyncServiceResult {
  configured: boolean;
  reachable: boolean;
  synced_movies: number;
  synced_series: number;
  synced_episodes: number;
  skipped: number;
  error: string | null;
}

export interface ArrSyncResponse {
  status: string;
  synced_at: string;
  radarr: ArrSyncServiceResult;
  sonarr: ArrSyncServiceResult;
}

export interface ArrWebhookEventRecord {
  id: number;
  source: 'radarr' | 'sonarr';
  event_type: string;
  title: string | null;
  file_path: string | null;
  origin_lang: string | null;
  action_taken: string | null;
  video_file_id: number | null;
  status: string;
  error_message: string | null;
  received_at: string;
}

export interface ArrEventsResponse {
  items: ArrWebhookEventRecord[];
  total: number;
}

export type VideoJobStatus =
  | 'queued'
  | 'running'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | 'rolled_back';

export interface VideoJobRecord {
  id: number;
  video_file_id: number;
  video_title: string | null;
  library_type: 'movie' | 'tv' | null;
  origin_lang: string | null;
  is_foreign_film: boolean;
  job_type: string;
  status: VideoJobStatus;
  stage: string;
  source_path: string | null;
  target_output_path: string | null;
  staging_temp_path: string | null;
  backup_path: string | null;
  backup_size_bytes: number | null;
  backup_deleted_at: string | null;
  backup_exists: boolean;
  used_staging: boolean;
  allow_video_transcode: boolean;
  hw_accel: string;
  keep_lossless: boolean;
  foreign_default_audio: string | null;
  progress_pct: number;
  fps: number | null;
  speed: string | null;
  eta_sec: number | null;
  eta_seconds: number | null;
  total_size_bytes: number | null;
  output_size_bytes: number | null;
  jellyfin_notified: boolean;
  arr_notified: boolean;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  rolled_back_at: string | null;
  can_cancel: boolean;
  can_rollback: boolean;
  can_delete_backup: boolean;
}

export interface VideoJobListResponse {
  items: VideoJobRecord[];
  total: number;
  counts: Record<string, number>;
}

export interface VideoJobCreateResponse {
  enqueued: number;
  jobs: VideoJobRecord[];
  skipped: Array<Record<string, unknown>>;
}

export function scanVideoLibraries(
  library: 'all' | 'movie' | 'tv' = 'all',
  forceReprobe = false,
): Promise<VideoScanResponse> {
  return fetchJson<VideoScanResponse>('/api/video/scan', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({library, force_reprobe: forceReprobe}),
  });
}

export function fetchVideoLibrary(options: {
  status?: string;
  foreign?: boolean;
  library?: string;
  q?: string;
} = {}): Promise<VideoLibraryResponse> {
  const params = new URLSearchParams();
  if (options.status && options.status !== 'ALL') params.set('status', options.status);
  if (options.foreign !== undefined) params.set('foreign', String(options.foreign));
  if (options.library && options.library !== 'all') params.set('library', options.library);
  if (options.q?.trim()) params.set('q', options.q.trim());
  const qs = params.toString();
  return fetchJson<VideoLibraryResponse>(qs ? `/api/video/library?${qs}` : '/api/video/library');
}

export function fetchVideoPlan(
  videoId: number,
  options: {keepLossless?: boolean; defaultAudio?: 'original' | 'english'} = {},
): Promise<VideoPlanResponse> {
  const params = new URLSearchParams();
  if (options.keepLossless !== undefined) params.set('keep_lossless', String(options.keepLossless));
  if (options.defaultAudio) params.set('default_audio', options.defaultAudio);
  const qs = params.toString();
  return fetchJson<VideoPlanResponse>(
    qs ? `/api/video/${videoId}/plan?${qs}` : `/api/video/${videoId}/plan`,
  );
}

export function confirmVideoOrigin(
  videoId: number,
  payload: {origin_lang: string; default_audio?: 'original' | 'english'},
): Promise<{video: VideoFileRecord; plan: VideoPlanResponse}> {
  return fetchJson<{video: VideoFileRecord; plan: VideoPlanResponse}>(
    `/api/video/files/${videoId}/confirm-origin`,
    {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload),
    },
  );
}

export function syncArrLibraries(): Promise<ArrSyncResponse> {
  return fetchJson<ArrSyncResponse>('/api/arr/sync', {method: 'POST'});
}

export function fetchArrEvents(limit = 30): Promise<ArrEventsResponse> {
  return fetchJson<ArrEventsResponse>(`/api/arr/events?limit=${limit}`);
}

export function enqueueVideoJobs(payload: {
  video_file_ids: number[];
  allow_video_transcode?: boolean;
  hw_accel?: 'cpu' | 'nvenc' | 'qsv';
  keep_lossless?: boolean;
  foreign_default_audio?: 'original' | 'english';
}): Promise<VideoJobCreateResponse> {
  return fetchJson<VideoJobCreateResponse>('/api/video/jobs', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload),
  });
}

export function fetchVideoJobs(status?: string): Promise<VideoJobListResponse> {
  const qs = status && status !== 'all' ? `?status=${encodeURIComponent(status)}` : '';
  return fetchJson<VideoJobListResponse>(`/api/video/jobs${qs}`);
}

export function cancelVideoJob(jobId: number): Promise<VideoJobRecord> {
  return fetchJson<VideoJobRecord>(`/api/video/jobs/${jobId}/cancel`, {method: 'POST'});
}

export function rollbackVideoJob(jobId: number): Promise<{ok: boolean; job: VideoJobRecord}> {
  return fetchJson<{ok: boolean; job: VideoJobRecord}>(`/api/video/jobs/${jobId}/rollback`, {
    method: 'POST',
  });
}

export function deleteVideoJobBackup(
  jobId: number,
): Promise<{ok: boolean; job_id: number; reclaimed_bytes: number}> {
  return fetchJson<{ok: boolean; job_id: number; reclaimed_bytes: number}>(
    `/api/video/jobs/${jobId}/backup`,
    {method: 'DELETE'},
  );
}

// ---------------------------------------------------------------------------
// MM Pass 6 API — Streaming Media Intake & Runtime Settings
// ---------------------------------------------------------------------------

export interface IntakeAudioTags {
  artist: string;
  album_artist: string;
  album: string;
  title: string;
  year: number | null;
  disc_no: number | null;
  disc_total: number | null;
  track_no: number | null;
  track_total: number | null;
}

export interface IntakeAudioAnomaly {
  code: string;
  severity: 'HIGH' | 'MEDIUM' | 'LOW';
  summary: string;
}

export interface IntakeItemRecord {
  intake_id: string;
  kind: 'video' | 'audio';
  source: 'intake' | 'path';
  filename: string;
  source_path: string;
  output_path: string;
  size_bytes: number;
  extension: string;
  format_detected: string | null;
  video_file_id: number | null;
  status: 'inspected' | 'fixed' | 'committed';
  tags: IntakeAudioTags;
  anomalies: IntakeAudioAnomaly[];
  committed_library: string | null;
  committed_path: string | null;
  created_at: string;
  updated_at: string;
}

export interface IntakeInspectResponse {
  intake: IntakeItemRecord;
  kind: 'video' | 'audio';
  video?: VideoFileRecord;
  plan?: VideoPlanResponse | null;
  audio?: {
    format_detected: string;
    format_mismatch: boolean;
    tags: IntakeAudioTags;
    anomalies: IntakeAudioAnomaly[];
    has_mb_ids?: boolean;
  };
}

export interface RuntimeSettingsRecord {
  arr_auto_remux_on_import: boolean;
  keep_lossless_audio_default: boolean;
  foreign_default_audio: 'original' | 'english';
  always_use_staging: boolean;
  external_enrichment_default: boolean;
  relocate_files_default: boolean;
  min_free_space_multiplier: number;
  staging_space_multiplier: number;
  video_max_concurrency: number;
  video_transcode_hw_accel: 'cpu' | 'nvenc' | 'qsv';
}

export function fetchIntakeItems(limit = 30): Promise<{items: IntakeItemRecord[]; total: number}> {
  return fetchJson<{items: IntakeItemRecord[]; total: number}>(`/api/intake?limit=${limit}`);
}

export function uploadIntakeFileWithProgress(
  file: File,
  onProgress: (info: {percent: number; mbps: number; loadedBytes: number; totalBytes: number}) => void,
): Promise<IntakeInspectResponse> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const formData = new FormData();
    formData.append('file', file, file.name);
    const startedAt = performance.now();

    xhr.upload.onprogress = (evt) => {
      if (!evt.lengthComputable) return;
      const elapsedSec = Math.max((performance.now() - startedAt) / 1000, 0.05);
      const mbps = evt.loaded / (1024 * 1024) / elapsedSec;
      const percent = evt.total > 0 ? Math.min(100, (evt.loaded / evt.total) * 100) : 0;
      onProgress({
        percent,
        mbps,
        loadedBytes: evt.loaded,
        totalBytes: evt.total,
      });
    };

    xhr.onload = () => {
      try {
        const parsed = JSON.parse(xhr.responseText || '{}');
        if (xhr.status >= 200 && xhr.status < 300) {
          resolve(parsed as IntakeInspectResponse);
        } else {
          reject(new Error(parsed?.detail || `Upload failed (${xhr.status})`));
        }
      } catch {
        reject(new Error(`Upload failed (${xhr.status})`));
      }
    };

    xhr.onerror = () => reject(new Error('Network error during media upload'));
    xhr.open('POST', '/api/intake/upload');
    xhr.setRequestHeader('Accept', 'application/json');
    xhr.send(formData);
  });
}

export function inspectIntakePath(serverPath: string): Promise<IntakeInspectResponse> {
  return fetchJson<IntakeInspectResponse>('/api/intake/path', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({path: serverPath}),
  });
}

export function applyIntakeAudioTags(
  intakeId: string,
  payload: Partial<IntakeAudioTags> & {id3v23?: boolean; strip_mb_ids?: boolean},
): Promise<{intake: IntakeItemRecord; audio: NonNullable<IntakeInspectResponse['audio']>}> {
  return fetchJson<{intake: IntakeItemRecord; audio: NonNullable<IntakeInspectResponse['audio']>}>(
    `/api/intake/${encodeURIComponent(intakeId)}/audio/apply`,
    {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload),
    },
  );
}

export function commitIntakeItem(
  intakeId: string,
  payload: {
    library: 'movies' | 'tv' | 'music';
    subfolder?: string;
    filename?: string;
    trigger_refresh?: boolean;
  },
): Promise<{intake: IntakeItemRecord; committed_path: string; library: string}> {
  return fetchJson<{intake: IntakeItemRecord; committed_path: string; library: string}>(
    `/api/intake/${encodeURIComponent(intakeId)}/commit`,
    {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload),
    },
  );
}

export function getIntakeDownloadUrl(intakeId: string): string {
  return `/api/intake/${encodeURIComponent(intakeId)}/download`;
}

export function fetchRuntimeSettings(): Promise<RuntimeSettingsRecord> {
  return fetchJson<RuntimeSettingsRecord>('/api/settings/runtime');
}

export function patchRuntimeSettings(
  patch: Partial<RuntimeSettingsRecord>,
): Promise<RuntimeSettingsRecord> {
  return fetchJson<RuntimeSettingsRecord>('/api/settings/runtime', {
    method: 'PATCH',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(patch),
  });
}





