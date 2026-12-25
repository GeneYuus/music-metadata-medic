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




