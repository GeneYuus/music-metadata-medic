import {useEffect, useRef, useState} from 'react';
import {Check, RefreshCw, ScanSearch} from 'lucide-react';

interface ScanStatusPayload {
  id?: number;
  status?: string;
  total_files?: number;
  scanned_files?: number;
  current_root?: string | null;
}

const POLL_MS = 2500;
const COMPLETE_MS = 5000;
const EXIT_MS = 160;

function formatEta(sec: number | null): string {
  if (!sec || !Number.isFinite(sec) || sec <= 0) return '';
  const s = Math.round(sec);
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return m > 0 ? `${m}m ${rem}s` : `${rem}s`;
}

function useScanPresence<T>(value: T | null, exitMs = EXIT_MS) {
  const isPresent = value !== null;
  const [mounted, setMounted] = useState(isPresent);
  const lastRef = useRef<T | null>(value);
  if (isPresent) lastRef.current = value;
  useEffect(() => {
    if (isPresent) {
      setMounted(true);
      return;
    }
    const reduced =
      typeof window !== 'undefined' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (reduced || exitMs <= 0) {
      setMounted(false);
      return;
    }
    const tid = setTimeout(() => setMounted(false), exitMs);
    return () => clearTimeout(tid);
  }, [isPresent, exitMs]);
  return {mounted, exiting: mounted && !isPresent, display: isPresent ? value : lastRef.current};
}

export function ScanProgressToast() {
  const [scan, setScan] = useState<ScanStatusPayload | null>(null);
  const [collapsed, setCollapsed] = useState(false);
  const [doneSummary, setDoneSummary] = useState<string | null>(null);
  const [rateFps, setRateFps] = useState<number | null>(null);

  const prevStatusRef = useRef<string | null>(null);
  const scanStartRef = useRef<number | null>(null);
  const emaRateRef = useRef<number | null>(null);
  const doneTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    let disposed = false;
    let timerId: ReturnType<typeof setTimeout> | null = null;
    let controller: AbortController | null = null;

    const schedule = (ms: number) => {
      if (disposed || document.hidden) return;
      if (timerId !== null) clearTimeout(timerId);
      timerId = setTimeout(() => void poll(), ms);
    };

    const poll = async () => {
      if (disposed || document.hidden) return;
      controller?.abort();
      controller = new AbortController();
      try {
        const res = await fetch('/api/scan/status', {
          signal: controller.signal,
          cache: 'no-store',
        });
        if (res.status === 404) {
          setScan(null);
          return;
        }
        if (!res.ok) return;
        const data = (await res.json()) as ScanStatusPayload | null;
        if (disposed || controller.signal.aborted) return;

        const st = (data?.status || '').toLowerCase();
        const isRunning = st === 'running' || st === 'queued' || st === 'scanning';
        const scanned = Math.max(0, Number(data?.scanned_files || 0));

        if (data && isRunning) {
          const now = Date.now();
          setDoneSummary(null);
          if (scanStartRef.current === null) scanStartRef.current = now;
          const elapsed = (now - scanStartRef.current) / 1000;
          if (elapsed >= 0.5 && scanned > 0) {
            const avg = scanned / elapsed;
            emaRateRef.current =
              emaRateRef.current === null ? avg : 0.25 * avg + 0.75 * emaRateRef.current;
            setRateFps(emaRateRef.current);
          }
          setScan(data);
        } else {
          if (
            prevStatusRef.current === 'running' ||
            prevStatusRef.current === 'queued' ||
            prevStatusRef.current === 'scanning'
          ) {
            setDoneSummary(`Scan complete (${scanned.toLocaleString()} files)`);
            if (doneTimerRef.current) clearTimeout(doneTimerRef.current);
            doneTimerRef.current = setTimeout(() => setDoneSummary(null), COMPLETE_MS);
          }
          scanStartRef.current = null;
          emaRateRef.current = null;
          setRateFps(null);
          setScan(null);
        }
        prevStatusRef.current = st || null;
      } catch {
        // ignore transient errors
      } finally {
        schedule(POLL_MS);
      }
    };

    const onVis = () => {
      if (document.hidden) {
        if (timerId !== null) clearTimeout(timerId);
        controller?.abort();
      } else {
        void poll();
      }
    };

    document.addEventListener('visibilitychange', onVis);
    void poll();
    return () => {
      disposed = true;
      if (timerId !== null) clearTimeout(timerId);
      if (doneTimerRef.current) clearTimeout(doneTimerRef.current);
      controller?.abort();
      document.removeEventListener('visibilitychange', onVis);
    };
  }, []);

  const payload = scan || doneSummary ? {scan, doneSummary} : null;
  const {mounted, exiting, display} = useScanPresence(payload, EXIT_MS);
  if (!mounted || !display) return null;

  const scanned = Math.max(0, Number(display.scan?.scanned_files || 0));
  const total = Math.max(0, Number(display.scan?.total_files || 0));
  const pct = total > 0 ? Math.min(100, (scanned / total) * 100) : null;
  const etaSec =
    rateFps && rateFps > 0.05 && total > scanned ? Math.ceil((total - scanned) / rateFps) : null;
  const eta = formatEta(etaSec);

  return (
    <section
      role="region"
      aria-label="Library scan progress"
      className={`pointer-events-auto w-full ${exiting ? 'fluent-toast-exit' : 'fluent-toast-enter'}`}
    >
      {!display.scan && display.doneSummary ? (
        <div className="fluent-liquid-glass flex items-center justify-between gap-2 rounded-xl px-3.5 py-2.5 text-foreground">
          <div className="flex items-center gap-2 min-w-0">
            <Check className="h-4 w-4 text-emerald-800 dark:text-emerald-400 shrink-0" />
            <span className="text-[12px] font-medium truncate">{display.doneSummary}</span>
          </div>
          <button
            type="button"
            onClick={() => setDoneSummary(null)}
            aria-label="Dismiss scan summary"
            className="text-[11px] text-muted-foreground hover:text-foreground px-1.5 py-0.5 rounded fluent-transition"
          >
            Dismiss
          </button>
        </div>
      ) : (
        <div className="fluent-liquid-glass rounded-xl text-foreground overflow-hidden">
          <button
            type="button"
            aria-expanded={!collapsed}
            aria-controls="mm-scan-progress-body"
            onClick={() => setCollapsed((v) => !v)}
            className="w-full flex items-center justify-between px-3.5 py-2.5 text-left hover:bg-[var(--fluent-layer-1-hover)] fluent-transition"
          >
            <div className="flex items-center gap-2 min-w-0">
              <RefreshCw className="h-3.5 w-3.5 text-[var(--fluent-accent)] animate-spin motion-reduce:animate-none shrink-0" />
              <span className="text-[12px] font-semibold tracking-tight truncate tabular-nums">
                {pct !== null ? `Library Scan \u00b7 ${pct.toFixed(0)}%` : 'Library Scan Running'}
              </span>
            </div>
            <span className="text-[11px] text-muted-foreground shrink-0 ml-2">
              {collapsed ? 'Show' : 'Hide'}
            </span>
          </button>

          <div
            id="mm-scan-progress-body"
            aria-hidden={collapsed}
            className="fluent-accordion"
            data-open={collapsed ? 'false' : 'true'}
          >
            <div className="min-h-0 overflow-hidden">
              <div className="px-3 pb-3 pt-2.5 space-y-2 border-t border-[var(--fluent-border)]">
                <div
                  role="progressbar"
                  aria-label="Library scan progress"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={pct !== null ? Math.round(pct) : undefined}
                  className="relative h-1.5 w-full rounded-full bg-[var(--fluent-border-strong)] overflow-hidden"
                >
                  {pct !== null ? (
                    <div
                      className="h-full w-full origin-left bg-[var(--fluent-accent)] transition-transform duration-300 ease-[cubic-bezier(0.1,0.9,0.2,1)]"
                      style={{transform: `scaleX(${pct / 100})`}}
                    />
                  ) : (
                    <div className="fluent-indeterminate-bar h-full w-2/5 origin-left rounded-full bg-[var(--fluent-accent)]" />
                  )}
                </div>

                <div className="flex items-center justify-between text-[11px] text-muted-foreground tabular-nums">
                  <span>
                    {total > 0
                      ? `${scanned.toLocaleString()} / ${total.toLocaleString()} files`
                      : `${scanned.toLocaleString()} files`}
                  </span>
                  <span>
                    {[rateFps && rateFps >= 1 ? `${Math.round(rateFps)}/s` : '', eta ? `ETA ${eta}` : '']
                      .filter(Boolean)
                      .join(' \u00b7 ') || 'Scanning...'}
                  </span>
                </div>

                {display.scan?.current_root && (
                  <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                    <ScanSearch className="h-3 w-3 shrink-0" />
                    <span title={display.scan.current_root} className="truncate">
                      {display.scan.current_root}
                    </span>
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}