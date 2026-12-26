import {ChevronDown, ChevronRight, Play, RefreshCw, X} from 'lucide-react';
import {AnimatePresence, motion} from 'motion/react';
import {useCallback, useEffect, useState} from 'react';
import {
  applyMusicFindings,
  executeBatch,
  fetchBatchPreflight,
  type ExecutionBatchRecord,
  type ExecutionPreflightResponse,
} from '../lib/api';
import {disclosureFadeVariants, fadeVariants} from '../lib/motion';
import {createSpecularHandlers} from '../lib/specular-fx';
import {
  clearStagedAnomalies,
  getStagedAnomalies,
  removeStagedAnomaly,
  subscribeStagedAnomalies,
  type StagedAnomalyItem,
} from '../lib/staged-anomalies';
import {cn} from '../lib/utils';

interface ExecuteBatchProps {
  onNavigateTriage: () => void;
  onNavigateHistory: () => void;
  onBatchComplete: () => void;
}

function formatKb(bytes: number): string {
  if (bytes <= 0) return '0 KB';
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

interface MonochromeSwitchRowProps {
  id: string;
  label: string;
  description: string;
  checked: boolean;
  disabled?: boolean;
  meta?: string;
  onChange: (next: boolean) => void;
}

function MonochromeSwitchRow({
  id,
  label,
  description,
  checked,
  disabled = false,
  meta,
  onChange,
}: MonochromeSwitchRowProps) {
  return (
    <div className="flex items-start justify-between gap-6 py-4 border-b border-border last:border-b-0">
      <div className="space-y-1 min-w-0">
        <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5">
          <label
            htmlFor={id}
            className={cn(
              'text-[14px] font-medium text-foreground',
              disabled ? 'opacity-60' : 'cursor-pointer',
            )}
          >
            {label}
          </label>
          {meta && (
            <span className="font-mono text-[12px] tabular-nums text-muted-foreground">
              {meta}
            </span>
          )}
        </div>
        <p className="text-[13px] text-muted-foreground leading-relaxed max-w-[64ch]">
          {description}
        </p>
      </div>

      <button
        id={id}
        type="button"
        role="switch"
        aria-checked={checked}
        disabled={disabled}
        onClick={() => onChange(!checked)}
        className={cn(
          'relative mt-0.5 inline-flex h-6 w-11 shrink-0 items-center border transition-colors cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed',
          checked
            ? 'border-accent bg-accent'
            : 'border-border-strong bg-background',
        )}
      >
        <span className="sr-only">{label}</span>
        <span
          aria-hidden="true"
          className={cn(
            'inline-block h-4 w-4 transition-transform',
            checked
              ? 'translate-x-5.5 bg-accent-foreground'
              : 'translate-x-1 bg-foreground',
          )}
        />
      </button>
    </div>
  );
}

export function ExecuteBatch({
  onNavigateTriage,
  onNavigateHistory,
  onBatchComplete,
}: ExecuteBatchProps) {
  const specular = createSpecularHandlers<HTMLDivElement>();

  const [preflight, setPreflight] = useState<ExecutionPreflightResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const [optimizeArtwork, setOptimizeArtwork] = useState(true);
  const [mirrorControl4, setMirrorControl4] = useState(false);
  const [relocateFiles, setRelocateFiles] = useState(false);

  const [executing, setExecuting] = useState(false);
  const [lastBatch, setLastBatch] = useState<ExecutionBatchRecord | null>(null);
  const [logExpanded, setLogExpanded] = useState(true);
  const [proposalsExpanded, setProposalsExpanded] = useState(false);
  const [stagedAnomalies, setStagedAnomalies] = useState<StagedAnomalyItem[]>(() => getStagedAnomalies());
  const [anomalyNotice, setAnomalyNotice] = useState<string | null>(null);

  useEffect(() => subscribeStagedAnomalies(() => setStagedAnomalies(getStagedAnomalies())), []);

  const loadPreflight = useCallback(async () => {
    setLoading(true);
    try {
      const data = await fetchBatchPreflight();
      setPreflight(data);
      setErrorMessage(null);
      if (!data.control4_mount_writable) {
        setMirrorControl4(false);
      }
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : 'Unable to load execution pre-flight summary',
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadPreflight();
  }, [loadPreflight]);

  const readyProposalsCount = preflight?.ready_proposals_count ?? 0;
  const readyCount = readyProposalsCount + stagedAnomalies.length;

  const handleExecute = useCallback(async () => {
    setExecuting(true);
    setErrorMessage(null);
    setAnomalyNotice(null);
    try {
      if (stagedAnomalies.length > 0) {
        const count = stagedAnomalies.length;
        const res = await applyMusicFindings({
          finding_ids: stagedAnomalies.map((x) => x.id),
          trigger_jellyfin_refresh: true,
          strip_mb_ids: true,
        });
        window.dispatchEvent(new Event('mm:music-batch-started'));
        clearStagedAnomalies();
        setStagedAnomalies([]);
        setAnomalyNotice(
          `Started rollback batch #${res.batch_id} for ${count} anomaly fix(es)...`,
        );
        for (let attempt = 0; attempt < 300; attempt++) {
          await new Promise((r) => window.setTimeout(r, 1000));
          const pollResp = await fetch(`/api/music/rollback/${res.batch_id}`);
          if (!pollResp.ok) break;
          const status = (await pollResp.json()) as {
            status?: string;
            total_items?: number;
            processed_items?: number;
            succeeded_items?: number;
            skipped_items?: number;
            failed_items?: number;
            progress_pct?: number;
            jellyfin_refresh_status?: string | null;
          };
          const done = status.processed_items ?? 0;
          const total = status.total_items ?? 0;
          const ok = status.succeeded_items ?? 0;
          const skip = status.skipped_items ?? 0;
          const fail = status.failed_items ?? 0;
          const pct = typeof status.progress_pct === 'number' ? ` (${status.progress_pct.toFixed(0)}%)` : '';
          if (status.status === 'completed' || status.status === 'failed') {
            const jf = status.jellyfin_refresh_status ? ` | Jellyfin: ${status.jellyfin_refresh_status}` : '';
            setAnomalyNotice(
              `Batch #${res.batch_id} ${status.status}: ${ok} updated, ${skip} skipped, ${fail} failed (${total} track(s))${jf}.`,
            );
            break;
          }
          setAnomalyNotice(
            `Batch #${res.batch_id} running: ${done}/${total} tracks${pct} (${ok} updated, ${skip} skipped, ${fail} failed)...`,
          );
        }
      }
      if (readyProposalsCount > 0) {
        const trackTotal = preflight?.total_tracks ?? readyProposalsCount;
        window.dispatchEvent(
          new CustomEvent('mm:atomic-batch-state', {
            detail: {
              id: `atomic-${Date.now()}`,
              status: 'running',
              title: `Executing Atomic Batch (${readyProposalsCount} proposals)`,
              detail: `Snapshotting & writing ${trackTotal} track(s)...`,
            },
          }),
        );
        const batch = await executeBatch({
          optimize_artwork: optimizeArtwork,
          mirror_control4: mirrorControl4,
          relocate_files: relocateFiles,
        });
        window.dispatchEvent(
          new CustomEvent('mm:atomic-batch-state', {
            detail: {
              id: `atomic-${batch.id}`,
              status: batch.status === 'failed' ? 'failed' : 'completed',
              title: `Atomic Batch #${batch.id} ${batch.status === 'failed' ? 'Failed' : 'Complete'}`,
              detail: `${batch.processed_tracks ?? trackTotal} track(s) processed | status: ${batch.status}`,
            },
          }),
        );
        setLastBatch(batch);
        setLogExpanded(true);
      }
      await loadPreflight();
      onBatchComplete();
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : 'Batch execution failed',
      );
    } finally {
      setExecuting(false);
    }
  }, [stagedAnomalies, readyProposalsCount, optimizeArtwork, mirrorControl4, relocateFiles, loadPreflight, onBatchComplete]);
  const canExecute =
    !loading && !executing && readyCount > 0 && Boolean(preflight?.any_mount_writable);

  return (
    <motion.section
      variants={fadeVariants}
      initial="initial"
      animate="animate"
      aria-label="Apply approved normalization changes"
      className="space-y-8"
    >
      {/* Header */}
      <div className="flex flex-wrap items-end justify-between gap-4 border-b border-border pb-5">
        <div className="space-y-1.5">
          <h1 className="text-[22px] font-semibold tracking-tight text-foreground">
            Apply Approved Changes
          </h1>
          <p className="text-[14px] text-muted-foreground max-w-[68ch]">
            Every track is snapshotted into the SQLite rollback ledger and artwork backup archive before any tag write or file relocation occurs.
          </p>
        </div>

        <button
          type="button"
          onClick={() => void loadPreflight()}
          disabled={loading || executing}
          className="inline-flex items-center gap-2 border border-border bg-background px-3.5 py-2 text-[12px] font-medium text-foreground hover:border-border-strong transition-colors whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-50"
        >
          <RefreshCw
            className={cn('h-3.5 w-3.5', loading && 'animate-spin')}
            aria-hidden="true"
          />
          <span>Refresh Pre-Flight</span>
        </button>
      </div>

      {errorMessage && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 border border-danger-border bg-danger-surface px-4 py-3 text-[13px] text-danger"
        >
          <span>{errorMessage}</span>
          <button
            type="button"
            onClick={() => setErrorMessage(null)}
            className="border border-danger-border px-3 py-1 text-[12px] font-medium hover:bg-background cursor-pointer"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Read-Only Guardrail Notice */}
      {!loading && preflight && !preflight.any_mount_writable && (
        <div
          role="status"
          className="border border-warning-border bg-warning-surface px-5 py-4 space-y-1.5"
        >
          <p className="text-[13px] font-medium text-warning">
            Music mounts are currently read-only (:ro)
          </p>
          <p className="text-[13px] text-foreground-secondary leading-relaxed">
            Writes remain safely blocked until you run{' '}
            <code className="font-mono text-[12px] text-foreground">
              scripts/enable-rw-pass3.ps1
            </code>{' '}
            after verifying the temporary-library end-to-end write and rollback test.
          </p>
        </div>
      )}

      {/* Pre-flight KPI Strip */}
      <div className="archival-card grid grid-cols-2 bg-surface sm:grid-cols-5 divide-y sm:divide-y-0 sm:divide-x divide-border-side">
        <div className="px-4 py-3.5 space-y-1">
          <p className="text-[12px] text-muted-foreground">Queued Proposals</p>
          <p className="font-mono text-[22px] font-medium tabular-nums text-foreground">
            {loading ? '—' : readyCount}
          </p>
        </div>
        <div className="px-4 py-3.5 space-y-1">
          <p className="text-[12px] text-muted-foreground">Tag Writes</p>
          <p className="font-mono text-[22px] font-medium tabular-nums text-foreground">
            {loading ? '—' : preflight?.tag_writes_count ?? 0}
          </p>
        </div>
        <div className="px-4 py-3.5 space-y-1">
          <p className="text-[12px] text-muted-foreground">Canonical Moves</p>
          <p className="font-mono text-[22px] font-medium tabular-nums text-foreground">
            {loading ? '—' : relocateFiles ? preflight?.file_moves_count ?? 0 : 0}
          </p>
        </div>
        <div className="px-4 py-3.5 space-y-1">
          <p className="text-[12px] text-muted-foreground">Oversized Cover Art</p>
          <p className="font-mono text-[22px] font-medium tabular-nums text-foreground">
            {loading ? '—' : optimizeArtwork ? preflight?.oversized_artwork_count ?? 0 : 0}
          </p>
        </div>
        <div className="px-4 py-3.5 space-y-1 col-span-2 sm:col-span-1">
          <p className="text-[12px] text-muted-foreground">Control4 Mirrors</p>
          <p className="font-mono text-[22px] font-medium tabular-nums text-foreground">
            {loading ? '—' : mirrorControl4 ? preflight?.control4_mirror_candidates ?? 0 : 0}
          </p>
        </div>
      </div>

      {anomalyNotice && (
        <div
          role="status"
          className="fluent-card px-4 py-3 text-[13px] text-emerald-800 dark:text-emerald-400 flex items-center justify-between gap-3"
        >
          <span>{anomalyNotice}</span>
          <button
            type="button"
            onClick={() => setAnomalyNotice(null)}
            className="text-muted-foreground hover:text-foreground cursor-pointer"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      )}

      {stagedAnomalies.length > 0 && (
        <div className="archival-card bg-surface border border-border-side overflow-hidden">
          <div className="flex items-center justify-between gap-3 px-4 py-3 border-b border-border">
            <div className="space-y-0.5">
              <h2 className="text-[14px] font-medium text-foreground">
                Queued Anomaly Fixes ({stagedAnomalies.length})
              </h2>
              <p className="text-[12px] text-muted-foreground">
                Staged from Library Anomaly Auditor. Executing creates a rollback snapshot, updates tags, and marks findings resolved.
              </p>
            </div>
            <button
              type="button"
              onClick={() => {
                clearStagedAnomalies();
                setStagedAnomalies([]);
              }}
              className="text-[12px] text-muted-foreground hover:text-foreground border border-border px-2.5 py-1 cursor-pointer"
            >
              Clear Queue
            </button>
          </div>
          <div className="divide-y divide-border max-h-64 overflow-y-auto">
            {stagedAnomalies.map((item) => (
              <div key={item.id} className="flex items-start justify-between gap-3 px-4 py-2.5 text-[12px]">
                <div className="min-w-0 space-y-0.5">
                  <div className="font-medium text-foreground">{item.summary}</div>
                  <div className="font-mono text-[11px] text-muted-foreground truncate">
                    {item.detector_code}{item.folder_rel_path ? ` · ${item.folder_rel_path}` : ''}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setStagedAnomalies(removeStagedAnomaly(item.id))}
                  aria-label={`Remove finding ${item.id} from batch`}
                  className="text-muted-foreground hover:text-foreground p-1 shrink-0 cursor-pointer"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 12-Column Settings & Pre-Flight Sheet */}
      {!loading && readyCount === 0 && !lastBatch ? (
        <div className="archival-card bg-surface px-6 py-10 text-center space-y-4">
          <div className="space-y-1.5">
            <h2 className="text-[16px] font-medium text-foreground">
              No approved proposals queued for execution
            </h2>
            <p className="text-[13px] text-muted-foreground max-w-[54ch] mx-auto">
              Approve or edit normalization proposals in the Triage Queue first. Once reviewed, they appear here for pre-flight verification and atomic execution.
            </p>
          </div>
          <div className="flex items-center justify-center gap-3 pt-1">
            <button
              type="button"
              onClick={onNavigateTriage}
              className="border border-accent bg-accent px-4 py-2 text-[13px] font-medium text-accent-foreground hover:opacity-90 transition-opacity cursor-pointer"
            >
              Open Triage Queue
            </button>
            <button
              type="button"
              onClick={onNavigateHistory}
              className="border border-border bg-background px-4 py-2 text-[13px] font-medium text-foreground hover:border-border-strong transition-colors cursor-pointer"
            >
              View Execution History
            </button>
          </div>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-8 lg:grid-cols-12 items-start">
          {/* Left 4 columns: Section Context */}
          <div className="lg:col-span-4 space-y-4">
            <div className="space-y-1.5">
              <h2 className="text-[15px] font-medium text-foreground">
                Execution Options
              </h2>
              <p className="text-[13px] text-muted-foreground leading-relaxed">
                Tags are written in-place first, followed by cover art downscaling and atomic relocation into{' '}
                <code className="font-mono text-[12px] text-foreground-secondary">
                  Album Artist/Album (Year)/Disc-Track - Title.ext
                </code>
                .
              </p>
            </div>

            <div className="border-t border-border pt-4 space-y-2 text-[12px] text-muted-foreground">
              <div className="flex items-center justify-between gap-2">
                <span>Jellyfin mount</span>
                <span className="font-mono tabular-nums text-foreground-secondary">
                  {preflight?.jellyfin_mount_writable ? 'read-write' : 'read-only'}
                </span>
              </div>
              <div className="flex items-center justify-between gap-2">
                <span>Control4 mount</span>
                <span className="font-mono tabular-nums text-foreground-secondary">
                  {preflight?.control4_mount_writable ? 'read-write' : 'read-only / absent'}
                </span>
              </div>
              <div className="flex items-center justify-between gap-2">
                <span>Artwork rollback archive</span>
                <span className="font-mono text-foreground-secondary">
                  /data/rollback_art
                </span>
              </div>
            </div>
          </div>

          {/* Right 8 columns: Monochrome Controls & Queued Proposal Breakdown */}
          <div className="lg:col-span-8 space-y-6">
            <div
              {...specular}
              className="archival-specular archival-card bg-surface px-5 py-1.5"
            >
              <MonochromeSwitchRow
                id="toggle-optimize-artwork"
                label="Control4 Cover Art Optimization"
                meta="800×800 · 500 KB max JPEG"
                description="Downscale embedded cover art exceeding 800×800 px or 500 KB to baseline JPEG (~85 quality) to stay under Control4's 1,000 MB Media Graphics ceiling. Original artwork bytes are saved to /data/rollback_art before replacement."
                checked={optimizeArtwork}
                disabled={executing}
                onChange={setOptimizeArtwork}
              />

              <MonochromeSwitchRow
                id="toggle-mirror-control4"
                label="Mirror Canonical Tags & Art to Control4"
                meta={
                  preflight?.control4_mount_writable
                    ? `${preflight.control4_mirror_candidates} match${preflight.control4_mirror_candidates === 1 ? '' : 'es'}`
                    : 'Control4 mount unavailable'
                }
                description="Apply matching canonical tag fixes and optimized cover art to existing tracks inside /music/control4 while keeping Control4 folder paths intact and creating zero duplicates in Jellyfin."
                checked={mirrorControl4}
                disabled={executing || !preflight?.control4_mount_writable}
                onChange={setMirrorControl4}
              />

              <MonochromeSwitchRow
                id="toggle-relocate-files"
                label="Relocate Files to Canonical Layout"
                meta="Sidecars moved · Empty folders pruned"
                description="Atomically move tagged files into Album Artist/Album (Year)/Disc-Track - Title.ext with Windows-safe path sanitization. Relocates cover.jpg/folder.jpg sidecars before removing newly emptied source folders."
                checked={relocateFiles}
                disabled={executing}
                onChange={setRelocateFiles}
              />
            </div>

            {/* Queued Proposals List (Collapsible) */}
            {preflight && preflight.proposals.length > 0 && (
              <div className="border border-border bg-background">
                <button
                  type="button"
                  onClick={() => setProposalsExpanded((v) => !v)}
                  aria-expanded={proposalsExpanded}
                  className="w-full flex items-center justify-between gap-4 border-b border-border bg-surface px-5 py-3 text-left cursor-pointer hover:bg-background/60 transition-colors"
                >
                  <span className="inline-flex items-center gap-2 text-[13px] font-medium text-foreground">
                    {proposalsExpanded ? (
                      <ChevronDown className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
                    ) : (
                      <ChevronRight className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
                    )}
                    <span>Queued Proposals</span>
                  </span>
                  <span className="font-mono text-[12px] tabular-nums text-muted-foreground">
                    {preflight.proposals.length} proposal
                    {preflight.proposals.length === 1 ? '' : 's'} | {preflight.total_tracks} track
                    {preflight.total_tracks === 1 ? '' : 's'} ({proposalsExpanded ? 'Hide' : 'Show'})
                  </span>
                </button>

                {proposalsExpanded && (
                <ul className="divide-y divide-border max-h-72 overflow-y-auto">
                  {preflight.proposals.map((prop) => (
                    <li
                      key={prop.id}
                      className="flex flex-wrap items-center justify-between gap-3 px-5 py-3 text-[13px]"
                    >
                      <div className="min-w-0 space-y-0.5">
                        <p className="text-foreground truncate">{prop.summary}</p>
                        <p className="text-[12px] text-muted-foreground">
                          {prop.kind === 'artist_normalization'
                            ? 'Artist normalization'
                            : 'Album consolidation'}
                          <span aria-hidden="true"> · </span>
                          <span className="capitalize">{prop.status}</span>
                        </p>
                      </div>
                      <div className="font-mono text-[12px] tabular-nums text-muted-foreground whitespace-nowrap shrink-0">
                        {prop.track_count} track{prop.track_count === 1 ? '' : 's'}
                        {relocateFiles && prop.move_count > 0
                          ? ` · ${prop.move_count} move${prop.move_count === 1 ? '' : 's'}`
                          : ''}
                      </div>
                    </li>
                  ))}
                </ul>
                )}
              </div>
            )}

            {/* Primary Execute Action Row */}
            <div className="archival-card flex flex-wrap items-center justify-between gap-4 bg-surface px-5 py-3.5">
              <div className="text-[13px] tabular-nums text-muted-foreground">
                {executing
                  ? 'Snapshotting tags and executing batch writes…'
                  : readyCount > 0
                    ? `Ready to snapshot and apply ${preflight?.total_tracks ?? 0} track${(preflight?.total_tracks ?? 0) === 1 ? '' : 's'}.`
                    : 'Queue is clear after latest run.'}
              </div>
              <div className="flex items-center gap-3 shrink-0">
                <button
                  type="button"
                  onClick={onNavigateHistory}
                  className="border border-border bg-background px-4 py-2 text-[13px] font-medium text-foreground hover:border-border-strong transition-colors whitespace-nowrap cursor-pointer"
                >
                  History & Rollback
                </button>
                <button
                  type="button"
                  onClick={() => void handleExecute()}
                  disabled={!canExecute}
                  className="inline-flex items-center gap-2 border border-accent bg-accent px-5 py-2 text-[13px] font-medium text-accent-foreground hover:opacity-90 transition-opacity whitespace-nowrap cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
                >
                  <Play className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{executing ? 'Applying Batch…' : 'Apply Approved Batch'}</span>
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Quiet Monochrome Progress & Collapsible Per-File Execution Log */}
      <AnimatePresence>
        {(executing || lastBatch) && (
          <motion.section
            key={lastBatch ? `batch-${lastBatch.id}` : 'batch-running'}
            variants={fadeVariants}
            initial="initial"
            animate="animate"
            exit="exit"
            aria-label="Batch execution progress and log"
            className="archival-card bg-surface"
          >
            <div className="px-5 py-3.5 space-y-3 border-b border-border-side">
              <div className="flex flex-wrap items-center justify-between gap-4">
                <div className="space-y-0.5">
                  <h2 className="text-[14px] font-medium tabular-nums text-foreground">
                    {executing
                      ? 'Executing Atomic Batch…'
                      : `Batch #${lastBatch?.id} · ${
                          lastBatch?.status === 'completed'
                            ? 'Completed cleanly'
                            : lastBatch?.status === 'completed_with_errors'
                              ? 'Completed with file errors'
                              : 'Execution failed'
                        }`}
                  </h2>
                  {lastBatch && (
                    <p className="text-[12px] text-muted-foreground font-mono tabular-nums">
                      {lastBatch.succeeded_items}/{lastBatch.total_items} succeeded
                      {lastBatch.failed_items > 0 ? ` · ${lastBatch.failed_items} failed` : ''}
                      {lastBatch.artwork_optimized_count > 0
                        ? ` · ${lastBatch.artwork_optimized_count} cover art resized (${formatKb(lastBatch.artwork_bytes_saved)} saved)`
                        : ''}
                      {lastBatch.mirrored_items_count > 0
                        ? ` · ${lastBatch.mirrored_items_count} Control4 mirrored`
                        : ''}
                    </p>
                  )}
                </div>

                {lastBatch && (
                  <button
                    type="button"
                    onClick={() => setLogExpanded((v) => !v)}
                    aria-expanded={logExpanded}
                    className="inline-flex items-center gap-1.5 border border-border bg-background px-3 py-1.5 text-[12px] text-foreground hover:border-border-strong cursor-pointer"
                  >
                    {logExpanded ? (
                      <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                    )}
                    <span>
                      {logExpanded ? 'Hide file log' : `Show file log (${lastBatch.items.length})`}
                    </span>
                  </button>
                )}
              </div>

              {/* Quiet monochrome progress bar */}
              <div
                role="progressbar"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={
                  executing
                    ? 55
                    : lastBatch && lastBatch.total_items > 0
                      ? Math.round(
                          ((lastBatch.succeeded_items + lastBatch.failed_items) /
                            lastBatch.total_items) *
                            100,
                        )
                      : 100
                }
                className="h-1 w-full bg-border overflow-hidden"
              >
                <div
                  className={cn(
                    'h-full transition-opacity',
                    lastBatch?.status === 'failed'
                      ? 'bg-danger'
                      : 'bg-foreground',
                    executing ? 'w-3/5 opacity-70' : 'w-full opacity-100',
                  )}
                />
              </div>
            </div>

            <AnimatePresence initial={false}>
              {lastBatch && logExpanded && (
                <motion.div
                  variants={disclosureFadeVariants}
                  initial="initial"
                  animate="animate"
                  exit="exit"
                  className="overflow-x-auto bg-background"
                >
                  <table className="w-full border-collapse text-left text-[12px]">
                    <thead>
                      <tr className="border-b border-border text-muted-foreground">
                        <th className="py-2.5 pl-6 pr-3 font-medium">Root</th>
                        <th className="py-2.5 px-3 font-medium">Original → Target Path</th>
                        <th className="py-2.5 px-3 font-medium">Cover Art</th>
                        <th className="py-2.5 pl-3 pr-6 text-right font-medium">Status</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {lastBatch.items.map((item) => (
                        <tr key={item.id} className="align-top">
                          <td className="py-2.5 pl-6 pr-3 font-mono text-muted-foreground whitespace-nowrap">
                            {item.is_control4_mirror ? 'control4 (mirror)' : item.library_root}
                          </td>
                          <td className="py-2.5 px-3 font-mono text-foreground-secondary space-y-0.5 break-all">
                            <div className="text-muted-foreground">− {item.original_path}</div>
                            {item.new_path !== item.original_path && (
                              <div className="text-foreground">+ {item.new_path}</div>
                            )}
                            {item.sidecar_moves.length > 0 && (
                              <div className="text-[11px] text-muted-foreground">
                                Relocated {item.sidecar_moves.length} sidecar image
                                {item.sidecar_moves.length === 1 ? '' : 's'}
                              </div>
                            )}
                            {item.error_message && (
                              <div className="text-danger">{item.error_message}</div>
                            )}
                          </td>
                          <td className="py-2.5 px-3 font-mono tabular-nums text-muted-foreground whitespace-nowrap">
                            {item.artwork_backup_path
                              ? `${formatKb(item.artwork_original_bytes)} → ${formatKb(item.artwork_new_bytes)}`
                              : 'Unchanged'}
                          </td>
                          <td className="py-2.5 pl-3 pr-6 text-right whitespace-nowrap">
                            <span
                              className={cn(
                                'font-medium',
                                item.status === 'completed'
                                  ? 'text-success'
                                  : 'text-danger',
                              )}
                            >
                              {item.status === 'completed' ? 'Completed' : 'Failed'}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </motion.div>
              )}
            </AnimatePresence>
          </motion.section>
        )}
      </AnimatePresence>
    </motion.section>
  );
}
