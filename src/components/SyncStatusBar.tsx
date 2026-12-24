import {Check, RefreshCw} from 'lucide-react';
import {AnimatePresence, motion} from 'motion/react';
import {useCallback, useEffect, useState} from 'react';
import {
  fetchSyncStatus,
  triggerJellyfinSync,
  type SyncStatusResponse,
} from '../lib/api';
import {fadeVariants} from '../lib/motion';
import {createSpecularHandlers} from '../lib/specular-fx';
import {cn} from '../lib/utils';

const CONTROL4_CHECK_STORAGE_PREFIX = 'mc-control4-rescan-done-';

interface SyncStatusBarProps {
  /** Incremented after a batch execution or rollback to refresh downstream sync metadata */
  syncVersion: number;
}

export function SyncStatusBar({syncVersion}: SyncStatusBarProps) {
  const specular = createSpecularHandlers<HTMLDivElement>();
  const [status, setStatus] = useState<SyncStatusResponse | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [feedback, setFeedback] = useState<{
    tone: 'success' | 'error';
    text: string;
  } | null>(null);
  const [control4Checked, setControl4Checked] = useState(false);

  const storageKey = `${CONTROL4_CHECK_STORAGE_PREFIX}${status?.last_batch_id ?? 'idle'}`;

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const next = await fetchSyncStatus();
        if (!cancelled) {
          setStatus(next);
        }
      } catch {
        // Keep bar calm if sync status cannot be read yet
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [syncVersion]);

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem(storageKey);
      setControl4Checked(saved === 'true');
    } catch {
      setControl4Checked(false);
    }
  }, [storageKey]);

  const handleToggleControl4Checklist = useCallback(() => {
    setControl4Checked((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(storageKey, String(next));
      } catch {
        // Ignore storage errors in private contexts
      }
      return next;
    });
  }, [storageKey]);

  const handleTriggerJellyfin = useCallback(async () => {
    setSyncing(true);
    setFeedback(null);
    try {
      const result = await triggerJellyfinSync();
      setFeedback({tone: 'success', text: result.message});
    } catch (err) {
      setFeedback({
        tone: 'error',
        text:
          err instanceof Error
            ? err.message
            : 'Unable to trigger Jellyfin library scan',
      });
    } finally {
      setSyncing(false);
    }
  }, []);

  return (
    <aside
      aria-label="Downstream media server sync"
      className="sticky bottom-0 z-20 border-t border-border archival-frosted"
    >
      <div
        {...specular}
        className="archival-specular mx-auto flex max-w-[1360px] flex-wrap items-center justify-between gap-x-6 gap-y-2 px-6 py-2.5 sm:px-8"
      >
        {/* Left: Jellyfin manual refresh action + stationary status feedback */}
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 min-w-0">
          <button
            type="button"
            onClick={() => void handleTriggerJellyfin()}
            disabled={syncing}
            className={cn(
              'inline-flex items-center gap-2 border px-3.5 py-1.5 text-[12px] font-medium transition-colors whitespace-nowrap shrink-0 cursor-pointer',
              status?.jellyfin_configured
                ? 'border-accent bg-accent text-accent-foreground hover:opacity-90 disabled:opacity-60'
                : 'border-border-strong bg-background text-foreground hover:border-foreground disabled:opacity-60',
            )}
          >
            <RefreshCw
              className={cn('h-3.5 w-3.5', syncing && 'animate-spin')}
              aria-hidden="true"
            />
            <span>{syncing ? 'Refreshing Jellyfin…' : 'Trigger Jellyfin Scan'}</span>
          </button>

          <div className="text-[12px] text-muted-foreground min-w-0">
            <AnimatePresence mode="wait">
              {feedback ? (
                <motion.span
                  key={feedback.text}
                  variants={fadeVariants}
                  initial="initial"
                  animate="animate"
                  exit="exit"
                  role={feedback.tone === 'error' ? 'alert' : 'status'}
                  className={cn(
                    'block truncate max-w-[520px]',
                    feedback.tone === 'success' ? 'text-success' : 'text-danger',
                  )}
                >
                  {feedback.text}
                </motion.span>
              ) : (
                <motion.span
                  key="jellyfin-meta"
                  variants={fadeVariants}
                  initial="initial"
                  animate="animate"
                  exit="exit"
                  className="inline-flex items-center gap-2 truncate"
                >
                  <span>
                    {status?.jellyfin_configured
                      ? `Jellyfin · ${status.jellyfin_url_host}`
                      : 'Jellyfin · set JELLYFIN_URL & JELLYFIN_API_KEY in .env'}
                  </span>
                  {status?.last_batch_id !== null &&
                    status?.last_batch_id !== undefined && (
                      <>
                        <span aria-hidden="true">·</span>
                        <span className="font-mono tabular-nums">
                          Last batch #{status.last_batch_id}
                        </span>
                      </>
                    )}
                </motion.span>
              )}
            </AnimatePresence>
          </div>
        </div>

        {/* Right: Inline Control4 Media Manager rescan checklist reminder */}
        <div className="flex items-center gap-3 shrink-0">
          <button
            type="button"
            role="checkbox"
            aria-checked={control4Checked}
            onClick={handleToggleControl4Checklist}
            className="inline-flex items-center gap-2.5 text-left text-[12px] text-foreground-secondary hover:text-foreground transition-colors cursor-pointer"
          >
            <span
              aria-hidden="true"
              className={cn(
                'flex h-4 w-4 shrink-0 items-center justify-center border transition-colors',
                control4Checked
                  ? 'border-accent bg-accent text-accent-foreground'
                  : 'border-border-strong bg-background',
              )}
            >
              {control4Checked && <Check className="h-3 w-3" strokeWidth={2.25} />}
            </span>
            <span className={cn(control4Checked && 'line-through text-muted-foreground')}>
              Control4 Media Manager: Update media database if file tags have changed
            </span>
          </button>
        </div>
      </div>
    </aside>
  );
}
