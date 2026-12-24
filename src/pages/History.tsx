import {ChevronDown, ChevronRight, RotateCcw, Search} from 'lucide-react';
import {AnimatePresence, motion} from 'motion/react';
import {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import {
  fetchBatchDetail,
  fetchBatches,
  rollbackBatch,
  type BatchStatus,
  type ExecutionBatchRecord,
  type RollbackBatchResponse,
} from '../lib/api';
import {
  backdropScrimVariants,
  disclosureFadeVariants,
  fadeVariants,
  glassModalVariants,
} from '../lib/motion';
import {cn} from '../lib/utils';

type HistoryFilter = 'all' | 'active' | 'rolled_back';

interface HistoryProps {
  onNavigateApply: () => void;
  onRollbackComplete: () => void;
}

function formatTimestamp(iso: string | null): string {
  if (!iso) return '—';
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function formatBytesSaved(bytes: number): string {
  if (bytes <= 0) return '—';
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function statusMeta(status: BatchStatus): {label: string; toneClass: string} {
  switch (status) {
    case 'completed':
      return {label: 'Completed', toneClass: 'text-success'};
    case 'completed_with_errors':
      return {label: 'Completed with errors', toneClass: 'text-warning'};
    case 'rolled_back':
      return {label: 'Rolled back', toneClass: 'text-muted-foreground'};
    case 'failed':
      return {label: 'Failed', toneClass: 'text-danger'};
    default:
      return {label: 'Running', toneClass: 'text-foreground'};
  }
}

export function History({onNavigateApply, onRollbackComplete}: HistoryProps) {
  const [batches, setBatches] = useState<ExecutionBatchRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  const [filter, setFilter] = useState<HistoryFilter>('all');
  const [searchQuery, setSearchQuery] = useState('');

  const [expandedBatchId, setExpandedBatchId] = useState<number | null>(null);
  const [detailsById, setDetailsById] = useState<
    Record<number, ExecutionBatchRecord>
  >({});
  const [loadingDetailId, setLoadingDetailId] = useState<number | null>(null);

  const [confirmBatch, setConfirmBatch] = useState<ExecutionBatchRecord | null>(
    null,
  );
  const [rollingBack, setRollingBack] = useState(false);
  const cancelBtnRef = useRef<HTMLButtonElement | null>(null);

  const loadBatches = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetchBatches();
      setBatches(res.items);
      setErrorMessage(null);
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : 'Unable to load execution history',
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadBatches();
  }, [loadBatches]);

  // Focus cancel button & bind Escape when confirmation modal opens
  useEffect(() => {
    if (!confirmBatch) return undefined;
    cancelBtnRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !rollingBack) {
        setConfirmBatch(null);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [confirmBatch, rollingBack]);

  const handleToggleExpand = useCallback(
    async (batchId: number) => {
      if (expandedBatchId === batchId) {
        setExpandedBatchId(null);
        return;
      }
      setExpandedBatchId(batchId);
      if (detailsById[batchId]) return;
      setLoadingDetailId(batchId);
      try {
        const detail = await fetchBatchDetail(batchId);
        setDetailsById((prev) => ({...prev, [batchId]: detail}));
      } catch (err) {
        setErrorMessage(
          err instanceof Error
            ? err.message
            : `Unable to load details for Batch #${batchId}`,
        );
      } finally {
        setLoadingDetailId(null);
      }
    },
    [expandedBatchId, detailsById],
  );

  const handleConfirmRollback = useCallback(async () => {
    if (!confirmBatch) return;
    setRollingBack(true);
    setErrorMessage(null);
    try {
      const res: RollbackBatchResponse = await rollbackBatch(confirmBatch.id);
      setDetailsById((prev) => ({...prev, [res.batch.id]: res.batch}));
      setBatches((prev) =>
        prev.map((b) => (b.id === res.batch.id ? {...res.batch, items: []} : b)),
      );
      setExpandedBatchId(res.batch.id);
      setFeedback(
        `Rolled back Batch #${res.batch.id}: restored ${res.restored_items} track${res.restored_items === 1 ? '' : 's'}` +
          (res.restored_artwork_count > 0
            ? `, ${res.restored_artwork_count} original cover art file${res.restored_artwork_count === 1 ? '' : 's'}`
            : '') +
          (res.restored_sidecars_count > 0
            ? `, ${res.restored_sidecars_count} sidecar${res.restored_sidecars_count === 1 ? '' : 's'}`
            : '') +
          (res.reopened_proposals_count > 0
            ? ` · reopened ${res.reopened_proposals_count} proposal${res.reopened_proposals_count === 1 ? '' : 's'}`
            : ''),
      );
      setConfirmBatch(null);
      onRollbackComplete();
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : 'Rollback operation failed',
      );
      setConfirmBatch(null);
    } finally {
      setRollingBack(false);
    }
  }, [confirmBatch, onRollbackComplete]);

  const filteredBatches = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return batches.filter((b) => {
      if (filter === 'active' && b.status === 'rolled_back') return false;
      if (filter === 'rolled_back' && b.status !== 'rolled_back') return false;
      if (!q) return true;
      return (
        `#${b.id}`.includes(q) ||
        String(b.id).includes(q) ||
        b.status.toLowerCase().includes(q) ||
        (b.error_message || '').toLowerCase().includes(q)
      );
    });
  }, [batches, filter, searchQuery]);

  return (
    <motion.section
      variants={fadeVariants}
      initial="initial"
      animate="animate"
      aria-label="Execution history and rollback ledger"
      className="space-y-6"
    >
      {/* Header */}
      <div className="flex flex-wrap items-end justify-between gap-4 border-b border-border pb-5">
        <div className="space-y-1.5">
          <h1 className="text-[22px] font-semibold tracking-tight text-foreground">
            Execution History & Rollback
          </h1>
          <p className="text-[14px] text-muted-foreground max-w-[68ch]">
            Every executed batch preserves full original tag snapshots, sidecar moves, and original cover art archives for one-click restoration.
          </p>
        </div>

        <button
          type="button"
          onClick={onNavigateApply}
          className="border border-border bg-background px-4 py-2 text-[12px] font-medium text-foreground hover:border-border-strong transition-colors whitespace-nowrap shrink-0 cursor-pointer"
        >
          Apply Approved Changes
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

      {feedback && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-3 border border-success-border bg-success-surface px-4 py-3 text-[13px] text-success"
        >
          <span>{feedback}</span>
          <button
            type="button"
            onClick={() => setFeedback(null)}
            className="border border-success-border px-3 py-1 text-[12px] font-medium hover:bg-background cursor-pointer"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Filter & Search Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div
          role="tablist"
          aria-label="Filter execution batches"
          className="inline-flex items-center border border-border bg-surface p-0.5"
        >
          {(
            [
              ['all', 'All Batches'],
              ['active', 'Active'],
              ['rolled_back', 'Rolled Back'],
            ] as const
          ).map(([val, label]) => (
            <button
              key={val}
              type="button"
              role="tab"
              aria-selected={filter === val}
              onClick={() => setFilter(val)}
              className={cn(
                'archival-tab-transition px-3.5 py-1.5 text-[12px] font-medium whitespace-nowrap cursor-pointer',
                filter === val
                  ? 'bg-background text-foreground'
                  : 'text-muted-foreground hover:text-foreground',
              )}
            >
              {label}
            </button>
          ))}
        </div>

        <label className="relative flex items-center w-full sm:w-64">
          <Search
            className="pointer-events-none absolute left-3 h-3.5 w-3.5 text-muted-foreground"
            aria-hidden="true"
          />
          <input
            type="search"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            aria-label="Filter execution batches by batch number or status"
            placeholder="Filter by batch # or status…"
            className="w-full border border-border bg-background py-1.5 pl-8 pr-3 text-[13px] text-foreground placeholder:text-muted-foreground focus:border-border-strong"
          />
        </label>
      </div>

      {/* Archival Execution Ledger Table */}
      {loading ? (
        <div className="space-y-2" aria-busy="true">
          {Array.from({length: 3}).map((_, idx) => (
            <div
              key={idx}
              className="archival-card h-[54px] bg-surface"
            />
          ))}
        </div>
      ) : filteredBatches.length === 0 ? (
        <div className="archival-card bg-surface px-6 py-10 text-center space-y-3">
          <p className="text-[14px] text-foreground">
            {batches.length === 0
              ? 'No execution batches recorded yet.'
              : 'No execution batches match the current filter.'}
          </p>
          <p className="text-[13px] text-muted-foreground max-w-[52ch] mx-auto">
            Executed tag writes and file reorganizations are logged here with complete original snapshots.
          </p>
        </div>
      ) : (
        <div className="archival-card bg-background overflow-x-auto">
          <table className="w-full border-collapse text-left text-[13px]">
            <thead>
              <tr className="border-b border-border-side bg-surface text-[12px] text-muted-foreground">
                <th className="py-2.5 pl-4 pr-3 font-medium">Batch</th>
                <th className="py-2.5 px-3 font-medium">Executed</th>
                <th className="py-2.5 px-3 font-medium">Scope</th>
                <th className="py-2.5 px-3 text-right font-medium">Tracks</th>
                <th className="py-2.5 px-3 text-right font-medium">Art Saved</th>
                <th className="py-2.5 px-3 font-medium">Status</th>
                <th className="py-2.5 pl-3 pr-4 text-right font-medium">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border-side">
              {filteredBatches.map((batch) => {
                const isExpanded = expandedBatchId === batch.id;
                const detail = detailsById[batch.id];
                const meta = statusMeta(batch.status);
                const canRollback =
                  batch.status !== 'rolled_back' &&
                  batch.status !== 'running' &&
                  batch.succeeded_items > 0;

                return (
                  <BatchTableRowGroup
                    key={batch.id}
                    batch={batch}
                    detail={detail}
                    isExpanded={isExpanded}
                    loadingDetail={loadingDetailId === batch.id}
                    statusLabel={meta.label}
                    statusTone={meta.toneClass}
                    canRollback={canRollback}
                    onToggleExpand={() => void handleToggleExpand(batch.id)}
                    onRequestRollback={() => setConfirmBatch(detail || batch)}
                  />
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Restrained Frosted-Scrim Rollback Confirmation Dialog */}
      <AnimatePresence>
        {confirmBatch && (
          <motion.div
            key="rollback-scrim"
            variants={backdropScrimVariants}
            initial="initial"
            animate="animate"
            exit="exit"
            onClick={() => {
              if (!rollingBack) setConfirmBatch(null);
            }}
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4"
          >
            <motion.div
              role="dialog"
              aria-modal="true"
              aria-labelledby="rollback-dialog-title"
              aria-describedby="rollback-dialog-desc"
              variants={glassModalVariants}
              initial="initial"
              animate="animate"
              exit="exit"
              onClick={(e) => e.stopPropagation()}
              className="w-full max-w-[480px] border border-border-strong archival-frosted p-6 space-y-5"
            >
              <div className="space-y-2">
                <h2
                  id="rollback-dialog-title"
                  className="text-[16px] font-semibold tabular-nums text-foreground"
                >
                  Rollback Batch #{confirmBatch.id}?
                </h2>
                <p
                  id="rollback-dialog-desc"
                  className="text-[13px] text-foreground-secondary leading-relaxed"
                >
                  This restores exact original embedded tags, moves all tracks and sidecars back to their pre-batch paths, restores any backed-up cover art from{' '}
                  <code className="font-mono text-[12px]">/data/rollback_art</code>
                  , and reopens the batch&apos;s proposals as approved.
                </p>
              </div>

              <dl className="grid grid-cols-3 border border-border bg-surface divide-x divide-border text-center">
                <div className="px-3 py-2.5">
                  <dt className="text-[11px] text-muted-foreground">Tracks</dt>
                  <dd className="font-mono text-[15px] font-medium tabular-nums text-foreground">
                    {confirmBatch.succeeded_items}
                  </dd>
                </div>
                <div className="px-3 py-2.5">
                  <dt className="text-[11px] text-muted-foreground">Cover Art</dt>
                  <dd className="font-mono text-[15px] font-medium tabular-nums text-foreground">
                    {confirmBatch.artwork_optimized_count}
                  </dd>
                </div>
                <div className="px-3 py-2.5">
                  <dt className="text-[11px] text-muted-foreground">C4 Mirrors</dt>
                  <dd className="font-mono text-[15px] font-medium tabular-nums text-foreground">
                    {confirmBatch.mirrored_items_count}
                  </dd>
                </div>
              </dl>

              <div className="flex items-center justify-end gap-3 pt-1">
                <button
                  ref={cancelBtnRef}
                  type="button"
                  disabled={rollingBack}
                  onClick={() => setConfirmBatch(null)}
                  className="border border-border bg-background px-4 py-2 text-[13px] font-medium text-foreground hover:border-border-strong transition-colors cursor-pointer disabled:opacity-50"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  disabled={rollingBack}
                  aria-label={`Confirm rollback of Batch #${confirmBatch.id}`}
                  onClick={() => void handleConfirmRollback()}
                  className="archival-tab-transition inline-flex items-center gap-2 border border-danger bg-danger px-4 py-2 text-[13px] font-medium text-danger-foreground hover:opacity-90 cursor-pointer disabled:opacity-55"
                >
                  <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{rollingBack ? 'Restoring…' : 'Confirm Rollback'}</span>
                </button>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.section>
  );
}

interface BatchTableRowGroupProps {
  batch: ExecutionBatchRecord;
  detail?: ExecutionBatchRecord;
  isExpanded: boolean;
  loadingDetail: boolean;
  statusLabel: string;
  statusTone: string;
  canRollback: boolean;
  onToggleExpand: () => void;
  onRequestRollback: () => void;
}

function BatchTableRowGroup({
  batch,
  detail,
  isExpanded,
  loadingDetail,
  statusLabel,
  statusTone,
  canRollback,
  onToggleExpand,
  onRequestRollback,
}: BatchTableRowGroupProps) {
  const scopeParts: string[] = [];
  if (batch.relocate_files) scopeParts.push('Relocate');
  if (batch.optimize_artwork) scopeParts.push('Art cap');
  if (batch.mirror_control4) scopeParts.push('C4 mirror');
  const scopeText = scopeParts.length > 0 ? scopeParts.join(' · ') : 'Tags only';

  return (
    <>
      <tr className="hover:bg-surface transition-colors">
        <td className="py-3 pl-4 pr-3 whitespace-nowrap">
          <button
            type="button"
            onClick={onToggleExpand}
            aria-expanded={isExpanded}
            aria-label={
              isExpanded
                ? `Collapse file records for Batch #${batch.id}`
                : `Expand file records for Batch #${batch.id}`
            }
            className="inline-flex items-center gap-2 font-mono font-medium tabular-nums text-foreground hover:underline cursor-pointer"
          >
            {isExpanded ? (
              <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
            )}
            <span>#{batch.id}</span>
          </button>
        </td>
        <td className="py-3 px-3 font-mono text-[12px] tabular-nums text-foreground-secondary whitespace-nowrap">
          {formatTimestamp(batch.completed_at || batch.started_at)}
        </td>
        <td className="py-3 px-3 text-[12px] text-muted-foreground whitespace-nowrap">
          {scopeText}
        </td>
        <td className="py-3 px-3 text-right font-mono text-[12px] tabular-nums text-foreground whitespace-nowrap">
          {batch.succeeded_items}/{batch.total_items}
          {batch.failed_items > 0 && (
            <span className="text-danger"> ({batch.failed_items} err)</span>
          )}
        </td>
        <td className="py-3 px-3 text-right font-mono text-[12px] tabular-nums text-muted-foreground whitespace-nowrap">
          {batch.artwork_optimized_count > 0
            ? `${batch.artwork_optimized_count} · ${formatBytesSaved(batch.artwork_bytes_saved)}`
            : '—'}
        </td>
        <td className="py-3 px-3 whitespace-nowrap">
          <span className={cn('text-[12px] font-medium', statusTone)}>
            {statusLabel}
          </span>
        </td>
        <td className="py-3 pl-3 pr-4 text-right whitespace-nowrap">
          {canRollback ? (
            <button
              type="button"
              aria-label={`Rollback Batch #${batch.id}`}
              onClick={onRequestRollback}
              className="archival-tab-transition inline-flex items-center gap-1.5 border border-border bg-background px-3 py-1 text-[12px] font-medium text-foreground hover:border-danger hover:text-danger cursor-pointer"
            >
              <RotateCcw className="h-3 w-3" aria-hidden="true" />
              <span>Rollback Batch</span>
            </button>
          ) : (
            <span className="text-[12px] text-muted-foreground font-mono tabular-nums">
              {batch.rolled_back_at ? formatTimestamp(batch.rolled_back_at) : '—'}
            </span>
          )}
        </td>
      </tr>

      {/* Layer 2 In-Place Expansion: Per-file rollback ledger */}
      {isExpanded && (
        <tr className="bg-surface">
          <td colSpan={7} className="p-0">
            <motion.div
              variants={disclosureFadeVariants}
              initial="initial"
              animate="animate"
              className="px-6 py-4 border-t border-border space-y-3"
            >
              {loadingDetail ? (
                <p className="text-[12px] text-muted-foreground">
                  Loading per-file rollback records…
                </p>
              ) : !detail || detail.items.length === 0 ? (
                <p className="text-[12px] text-muted-foreground">
                  No per-file records captured for this batch.
                </p>
              ) : (
                <div className="overflow-x-auto border border-border bg-background">
                  <table className="w-full border-collapse text-left text-[12px]">
                    <thead>
                      <tr className="border-b border-border bg-surface text-muted-foreground">
                        <th className="py-2 pl-4 pr-3 font-medium">Root</th>
                        <th className="py-2 px-3 font-medium">Paths & Tag Snapshot</th>
                        <th className="py-2 px-3 font-medium">Artwork Backup</th>
                        <th className="py-2 pl-3 pr-4 text-right font-medium">Item Status</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {detail.items.map((item) => (
                        <tr key={item.id} className="align-top">
                          <td className="py-2.5 pl-4 pr-3 font-mono text-muted-foreground whitespace-nowrap">
                            {item.is_control4_mirror
                              ? 'control4 (mirror)'
                              : item.library_root}
                          </td>
                          <td className="py-2.5 px-3 font-mono space-y-0.5 break-all">
                            <div className="text-muted-foreground">
                              Before: {item.original_path}
                            </div>
                            {item.new_path !== item.original_path && (
                              <div className="text-foreground">
                                After: {item.new_path}
                              </div>
                            )}
                            {item.sidecar_moves.length > 0 && (
                              <div className="text-[11px] text-muted-foreground">
                                Sidecars: {item.sidecar_moves.length} relocated
                              </div>
                            )}
                            {item.error_message && (
                              <div className="text-danger">{item.error_message}</div>
                            )}
                          </td>
                          <td className="py-2.5 px-3 font-mono tabular-nums text-muted-foreground whitespace-nowrap">
                            {item.artwork_backup_path
                              ? `${formatBytesSaved(item.artwork_original_bytes)} → ${formatBytesSaved(item.artwork_new_bytes)}`
                              : '—'}
                          </td>
                          <td className="py-2.5 pl-3 pr-4 text-right whitespace-nowrap">
                            <span
                              className={cn(
                                'font-medium',
                                item.status === 'completed'
                                  ? 'text-success'
                                  : item.status === 'rolled_back'
                                    ? 'text-muted-foreground'
                                    : 'text-danger',
                              )}
                            >
                              {item.status === 'completed'
                                ? 'Applied'
                                : item.status === 'rolled_back'
                                  ? 'Restored'
                                  : item.status === 'rollback_failed'
                                    ? 'Rollback failed'
                                    : 'Failed'}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </motion.div>
          </td>
        </tr>
      )}
    </>
  );
}
