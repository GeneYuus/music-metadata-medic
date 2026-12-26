import {AlertCircle, CheckCircle2, RefreshCw, X} from 'lucide-react';
import {useCallback, useEffect, useRef, useState} from 'react';

interface RollbackBatchSummary {
  batch_id: number;
  status: string;
  total_items?: number;
  processed_items?: number;
  succeeded_items?: number;
  skipped_items?: number;
  failed_items?: number;
  progress_pct?: number;
  jellyfin_refresh_status?: string | null;
}

interface AtomicLiveStatus {
  status: 'idle' | 'running' | 'completed' | 'completed_with_errors' | 'failed';
  batch_id: number | null;
  phase: string;
  processed: number;
  total: number;
  succeeded: number;
  failed: number;
  art_optimized: number;
  progress_pct: number;
  tracks_per_sec: number;
  eta_seconds: number | null;
  current_file: string;
  error?: string | null;
}

function formatEta(secs: number | null): string {
  if (secs === null || secs <= 0) return '';
  if (secs < 60) return `ETA ${secs}s`;
  const m = Math.floor(secs / 60);
  const s = secs % 60;
  return `ETA ${m}m ${s}s`;
}

export function MusicBatchToast() {
  const [batch, setBatch] = useState<RollbackBatchSummary | null>(null);
  const [dismissedId, setDismissedId] = useState<number | null>(null);
  const [atomicLive, setAtomicLive] = useState<AtomicLiveStatus | null>(null);
  const [dismissedAtomicId, setDismissedAtomicId] = useState<number | null>(null);
  const trackedActiveIdRef = useRef<number | null>(null);
  const sawAtomicRunningRef = useRef(false);

  const pollRollback = useCallback(async () => {
    try {
      const resp = await fetch('/api/music/rollback?limit=5');
      if (!resp.ok) return;
      const raw = (await resp.json()) as
        | RollbackBatchSummary[]
        | {batches?: RollbackBatchSummary[]; items?: RollbackBatchSummary[]};
      const list: RollbackBatchSummary[] = Array.isArray(raw)
        ? raw
        : (raw.batches ?? raw.items ?? []);
      if (list.length === 0) return;
      const active = list.find(
        (b) => b.status === 'in_progress' || b.status === 'queued' || b.status === 'running',
      );
      if (active) {
        trackedActiveIdRef.current = active.batch_id;
        setBatch(active);
        return;
      }
      if (trackedActiveIdRef.current !== null) {
        const finished = list.find((b) => b.batch_id === trackedActiveIdRef.current);
        if (finished) setBatch(finished);
      }
    } catch {
      // ignore transient errors
    }
  }, []);

  const pollAtomic = useCallback(async () => {
    try {
      const resp = await fetch('/api/batches/live');
      if (!resp.ok) return;
      const data = (await resp.json()) as AtomicLiveStatus;
      if (data.status === 'running') {
        sawAtomicRunningRef.current = true;
        setAtomicLive(data);
        return;
      }
      if (sawAtomicRunningRef.current && data.status !== 'idle') {
        setAtomicLive(data);
      }
    } catch {
      // ignore transient errors
    }
  }, []);

  useEffect(() => {
    void pollRollback();
    void pollAtomic();
    const onStarted = () => {
      setDismissedId(null);
      void pollRollback();
    };
    const onAtomic = () => {
      sawAtomicRunningRef.current = true;
      setDismissedAtomicId(null);
      void pollAtomic();
    };
    window.addEventListener('mm:music-batch-started', onStarted);
    window.addEventListener('mm:atomic-batch-state', onAtomic);
    return () => {
      window.removeEventListener('mm:music-batch-started', onStarted);
      window.removeEventListener('mm:atomic-batch-state', onAtomic);
    };
  }, [pollRollback, pollAtomic]);

  const isRollbackRunning =
    batch !== null &&
    (batch.status === 'in_progress' || batch.status === 'queued' || batch.status === 'running');
  const isAtomicRunning = atomicLive?.status === 'running';

  useEffect(() => {
    const id = window.setInterval(
      () => {
        void pollRollback();
        void pollAtomic();
      },
      isRollbackRunning || isAtomicRunning ? 1000 : 5000,
    );
    return () => window.clearInterval(id);
  }, [isRollbackRunning, isAtomicRunning, pollRollback, pollAtomic]);

  const showRollback = batch !== null && dismissedId !== batch.batch_id;
  const showAtomic =
    atomicLive !== null &&
    atomicLive.status !== 'idle' &&
    (atomicLive.batch_id === null || dismissedAtomicId !== atomicLive.batch_id);

  if (!showRollback && !showAtomic) return null;

  const done = batch?.processed_items ?? 0;
  const total = batch?.total_items ?? 0;
  const ok = batch?.succeeded_items ?? 0;
  const skip = batch?.skipped_items ?? 0;
  const fail = batch?.failed_items ?? 0;
  const pct =
    typeof batch?.progress_pct === 'number'
      ? Math.max(0, Math.min(100, batch.progress_pct))
      : total > 0
        ? Math.round((done / total) * 100)
        : 0;

  return (
    <>
      {showAtomic && atomicLive && (
        <div
          role="status"
          aria-live="polite"
          className="pointer-events-auto fluent-card border border-border-side bg-surface/95 backdrop-blur-md px-3.5 py-3 shadow-lg space-y-2 text-[12px]"
        >
          <div className="flex items-start justify-between gap-2">
            <div className="flex items-center gap-2 min-w-0">
              {isAtomicRunning ? (
                <RefreshCw className="h-3.5 w-3.5 animate-spin text-[var(--fluent-accent)] shrink-0" />
              ) : atomicLive.status === 'failed' ? (
                <AlertCircle className="h-3.5 w-3.5 text-danger shrink-0" />
              ) : (
                <CheckCircle2 className="h-3.5 w-3.5 text-success shrink-0" />
              )}
              <span className="font-medium text-foreground truncate">
                {isAtomicRunning
                  ? `Atomic Batch #${atomicLive.batch_id ?? ''} (${atomicLive.phase === 'finalizing' ? 'Finalizing' : 'Writing'})`
                  : atomicLive.status === 'failed'
                    ? `Atomic Batch #${atomicLive.batch_id ?? ''} Failed`
                    : `Atomic Batch #${atomicLive.batch_id ?? ''} Complete`}
              </span>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
                {atomicLive.progress_pct.toFixed(1)}%
              </span>
              {!isAtomicRunning && (
                <button
                  type="button"
                  onClick={() => {
                    setDismissedAtomicId(atomicLive.batch_id ?? -1);
                    sawAtomicRunningRef.current = false;
                  }}
                  aria-label="Dismiss atomic batch status"
                  className="text-muted-foreground hover:text-foreground cursor-pointer"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          </div>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-border">
            <div
              className="h-full bg-[var(--fluent-accent)] transition-all duration-300"
              style={{width: `${Math.max(0, Math.min(100, atomicLive.progress_pct))}%`}}
            />
          </div>
          <div className="font-mono text-[11px] tabular-nums text-muted-foreground">
            {atomicLive.processed.toLocaleString()}/{atomicLive.total.toLocaleString()} tracks
            {isAtomicRunning && atomicLive.tracks_per_sec > 0
              ? ` | ${atomicLive.tracks_per_sec.toFixed(1)} trk/s`
              : ''}
            {isAtomicRunning && formatEta(atomicLive.eta_seconds)
              ? ` | ${formatEta(atomicLive.eta_seconds)}`
              : ''}
          </div>
          <div className="font-mono text-[11px] tabular-nums text-muted-foreground">
            {atomicLive.succeeded.toLocaleString()} ok | {atomicLive.failed} failed
            {atomicLive.art_optimized > 0 ? ` | ${atomicLive.art_optimized} art opt` : ''}
          </div>
          {atomicLive.current_file && (
            <div className="font-mono text-[10px] text-muted-foreground truncate" title={atomicLive.current_file}>
              {atomicLive.current_file}
            </div>
          )}
          {atomicLive.error && (
            <div className="font-mono text-[11px] text-danger break-words">{atomicLive.error}</div>
          )}
        </div>
      )}

      {showRollback && batch && (
        <div
          role="status"
          aria-live="polite"
          className="pointer-events-auto fluent-card border border-border-side bg-surface/95 backdrop-blur-md px-3.5 py-3 shadow-lg space-y-2 text-[12px]"
        >
          <div className="flex items-start justify-between gap-2">
            <div className="flex items-center gap-2 min-w-0">
              {isRollbackRunning ? (
                <RefreshCw className="h-3.5 w-3.5 animate-spin text-[var(--fluent-accent)] shrink-0" />
              ) : batch.status === 'failed' ? (
                <AlertCircle className="h-3.5 w-3.5 text-danger shrink-0" />
              ) : (
                <CheckCircle2 className="h-3.5 w-3.5 text-success shrink-0" />
              )}
              <span className="font-medium text-foreground truncate">
                {isRollbackRunning
                  ? `Tag Batch #${batch.batch_id} Running`
                  : batch.status === 'failed'
                    ? `Tag Batch #${batch.batch_id} Failed`
                    : `Tag Batch #${batch.batch_id} Complete`}
              </span>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              {isRollbackRunning && (
                <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
                  {pct.toFixed(0)}%
                </span>
              )}
              {!isRollbackRunning && (
                <button
                  type="button"
                  onClick={() => {
                    setDismissedId(batch.batch_id);
                    trackedActiveIdRef.current = null;
                  }}
                  aria-label="Dismiss batch status"
                  className="text-muted-foreground hover:text-foreground cursor-pointer"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          </div>
          {isRollbackRunning && (
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-border">
              <div
                className="h-full bg-[var(--fluent-accent)] transition-all duration-300"
                style={{width: `${pct}%`}}
              />
            </div>
          )}
          <div className="font-mono text-[11px] tabular-nums text-muted-foreground">
            {done}/{total} tracks | {ok} updated, {skip} skipped, {fail} failed
            {batch.jellyfin_refresh_status ? ` | Jellyfin: ${batch.jellyfin_refresh_status}` : ''}
          </div>
        </div>
      )}
    </>
  );
}