import {AlertCircle, CheckCircle2, Radio, RefreshCw, X} from 'lucide-react';
import {useCallback, useEffect, useRef, useState} from 'react';

interface C4RebuildStatus {
  status: 'idle' | 'running' | 'completed' | 'failed';
  stage: string;
  progress_pct: number;
  message: string;
  albums?: number | null;
  songs?: number | null;
  covers?: number | null;
  dups?: number | null;
  size_mb?: number | null;
  started_at?: string | null;
  completed_at?: string | null;
  error?: string | null;
}

export function C4RebuildToast() {
  const [job, setJob] = useState<C4RebuildStatus | null>(null);
  const [dismissedAt, setDismissedAt] = useState<string | null>(null);
  const sawRunningRef = useRef(false);

  const poll = useCallback(async () => {
    try {
      const resp = await fetch('/api/sync/control4/rebuild/status');
      if (!resp.ok) return;
      const data = (await resp.json()) as C4RebuildStatus;
      if (data.status === 'running') {
        sawRunningRef.current = true;
        setJob(data);
        return;
      }
      if (sawRunningRef.current && (data.status === 'completed' || data.status === 'failed')) {
        setJob(data);
        if (data.status === 'completed') {
          window.dispatchEvent(new Event('mm:c4-rebuild-finished'));
        }
      }
    } catch {
      // ignore transient errors
    }
  }, []);

  useEffect(() => {
    void poll();
    const onStart = () => {
      sawRunningRef.current = true;
      setDismissedAt(null);
      void poll();
    };
    window.addEventListener('mm:c4-rebuild-started', onStart);
    return () => window.removeEventListener('mm:c4-rebuild-started', onStart);
  }, [poll]);

  const isRunning = job?.status === 'running';

  useEffect(() => {
    const ms = isRunning ? 1000 : 8000;
    const id = window.setInterval(() => void poll(), ms);
    return () => window.clearInterval(id);
  }, [isRunning, poll]);

  if (!job || job.status === 'idle') return null;
  const key = job.completed_at ?? job.started_at ?? 'active';
  if (dismissedAt === key) return null;

  const pct = Math.max(0, Math.min(100, job.progress_pct ?? 0));
  const isFailed = job.status === 'failed';

  return (
    <div
      role="status"
      aria-live="polite"
      className="pointer-events-auto fluent-card border border-border-side bg-surface/95 backdrop-blur-md px-3.5 py-3 shadow-lg space-y-2 text-[12px]"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          {isRunning ? (
            <RefreshCw className="h-3.5 w-3.5 animate-spin text-[var(--fluent-accent)] shrink-0" />
          ) : isFailed ? (
            <AlertCircle className="h-3.5 w-3.5 text-danger shrink-0" />
          ) : (
            <CheckCircle2 className="h-3.5 w-3.5 text-success shrink-0" />
          )}
          <Radio className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
          <span className="font-medium text-foreground truncate">
            {isRunning
              ? 'Rebuilding Control4 DB'
              : isFailed
                ? 'Control4 DB Rebuild Failed'
                : 'Control4 DB Ready'}
          </span>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {isRunning && (
            <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
              {pct.toFixed(0)}%
            </span>
          )}
          {!isRunning && (
            <button
              type="button"
              onClick={() => {
                setDismissedAt(key);
                sawRunningRef.current = false;
              }}
              aria-label="Dismiss Control4 rebuild status"
              className="text-muted-foreground hover:text-foreground cursor-pointer"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>

      {isRunning && (
        <div className="h-1.5 w-full overflow-hidden rounded-full bg-border">
          <div
            className="h-full bg-[var(--fluent-accent)] transition-all duration-300"
            style={{width: `${pct}%`}}
          />
        </div>
      )}

      <div className="font-mono text-[11px] text-muted-foreground break-words">
        {job.message}
      </div>
    </div>
  );
}