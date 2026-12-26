import {Check, CheckCheck, ChevronDown, ChevronRight, Play, RefreshCw, RotateCcw, Search, X} from 'lucide-react';
import {useCallback, useEffect, useState} from 'react';
import {
  applyMusicFindings,
  dismissMusicAuditFinding,
  fetchMusicAuditFindings,
  reopenMusicAuditFinding,
  runMusicAudit,
  type AuditFindingStatusFilter,
  type AuditSeverity,
  type AuditSeverityFilter,
  type DetectorCode,
  type DetectorCodeFilter,
  type MusicAuditFindingRecord,
  type MusicAuditFindingsResponse,
  type MusicAuditRunResponse,
} from '../lib/api';
import {
  addStagedAnomalies,
  getStagedAnomalies,
  subscribeStagedAnomalies,
  type StagedAnomalyItem,
} from '../lib/staged-anomalies';
import {cn} from '../lib/utils';

interface MusicAnomalyAuditorProps {
  onTriggerScan: () => void;
  onFindingsApplied?: () => void;
}

const DETECTOR_LABELS: Record<DetectorCode, string> = {
  SINGLE_ARTIST_AA_MISMATCH: 'Single-Artist AA Mismatch',
  SPLIT_SINGLE_MISATTRIBUTION: 'Split-Single Misattribution',
  CATALOG_OR_DATE_IN_AA: 'Catalog / Date in AA',
  MULTI_ARTIST_NON_VA_SPLIT: 'Multi-Artist Non-VA Split',
  SHATTERED_BOX_SET: 'Shattered Box Set',
  CROSS_FOLDER_ALBUM_SPLIT: 'Cross-Folder Album Split',
  APPLEDOUBLE_OR_CORRUPT: 'AppleDouble / Corrupt Header',
  FOLDER_VS_TAG_DRIFT: 'Folder vs. Tag Drift',
};

const ALL_DETECTOR_OPTIONS: DetectorCode[] = [
  'SINGLE_ARTIST_AA_MISMATCH',
  'SPLIT_SINGLE_MISATTRIBUTION',
  'CATALOG_OR_DATE_IN_AA',
  'MULTI_ARTIST_NON_VA_SPLIT',
  'SHATTERED_BOX_SET',
  'CROSS_FOLDER_ALBUM_SPLIT',
  'APPLEDOUBLE_OR_CORRUPT',
  'FOLDER_VS_TAG_DRIFT',
];

function severityMeta(sev: AuditSeverity): {label: string; toneClass: string} {
  if (sev === 'HIGH') return {label: 'High', toneClass: 'text-danger'};
  if (sev === 'MEDIUM') return {label: 'Medium', toneClass: 'text-warning'};
  return {label: 'Low', toneClass: 'text-muted-foreground'};
}

function summarizeProposal(finding: MusicAuditFindingRecord): string {
  const diff = finding.proposed_diff || {};
  const aa = diff.album_artist as {from?: unknown; to?: string | null} | undefined;
  const alb = diff.album as {from?: unknown; to?: string | null} | undefined;
  const parts: string[] = [];
  if (aa && typeof aa === 'object' && 'to' in aa && aa.to) {
    parts.push(`AA → ${aa.to}`);
  }
  if (alb && typeof alb === 'object' && 'to' in alb && alb.to) {
    parts.push(`Album → ${alb.to}`);
  }
  if (typeof diff.consolidate_to_box_set_root === 'string') {
    parts.push(`Box Set → ${diff.consolidate_to_box_set_root}`);
  }
  if (diff.action === 'safe_cleanup_confirmation') {
    parts.push('Safe cleanup (confirm)');
  } else if (diff.action === 'manual_inspection') {
    parts.push('Manual inspection');
  } else if (Array.isArray(diff.options)) {
    parts.push('Merge or disambiguate');
  }
  return parts.join(' · ') || 'Inspect proposed diff';
}

function formatDiffValue(val: unknown): string {
  if (val === null || val === undefined) return '—';
  if (Array.isArray(val)) {
    return val.length > 0 ? val.join(', ') : '—';
  }
  return String(val);
}

export function MusicAnomalyAuditor({
  onTriggerScan,
  onFindingsApplied,
}: MusicAnomalyAuditorProps) {
  const [statusFilter, setStatusFilter] = useState<AuditFindingStatusFilter>('open');
  const [severityFilter, setSeverityFilter] = useState<AuditSeverityFilter>('ALL');
  const [codeFilter, setCodeFilter] = useState<DetectorCodeFilter>('ALL');
  const [searchInput, setSearchInput] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [page, setPage] = useState(1);

  const [data, setData] = useState<MusicAuditFindingsResponse | null>(null);
  const [lastRun, setLastRun] = useState<MusicAuditRunResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [applyingSelected, setApplyingSelected] = useState(false);
  const [applyStatusMessage, setApplyStatusMessage] = useState<string | null>(null);
  const [selectedMap, setSelectedMap] = useState(() => new Map<number, MusicAuditFindingRecord>());
  const [selectingAll, setSelectingAll] = useState(false);
  const selectedIds = selectedMap;
  const [mutatingId, setMutatingId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [expandedIds, setExpandedIds] = useState<Set<number>>(() => new Set());
  const [dismissReasons, setDismissReasons] = useState<Record<number, string>>({});

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(searchInput);
      setPage(1);
    }, 150);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  const loadFindings = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetchMusicAuditFindings({
        status: statusFilter,
        severity: severityFilter,
        code: codeFilter,
        q: debouncedSearch,
        page,
        pageSize: 50,
      });
      setData(res);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load anomaly audit findings');
    } finally {
      setLoading(false);
    }
  }, [statusFilter, severityFilter, codeFilter, debouncedSearch, page]);

  useEffect(() => {
    void loadFindings();
  }, [loadFindings]);

  const handleRunAudit = useCallback(async () => {
    setRunning(true);
    setError(null);
    try {
      const res = await runMusicAudit();
      setLastRun(res);
      setPage(1);
      await loadFindings();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to execute music anomaly audit');
    } finally {
      setRunning(false);
    }
  }, [loadFindings]);

  const handleDismiss = useCallback(
    async (findingId: number) => {
      setMutatingId(findingId);
      setError(null);
      try {
        const reason = dismissReasons[findingId]?.trim() || undefined;
        await dismissMusicAuditFinding(findingId, reason);
        await loadFindings();
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Unable to dismiss finding');
      } finally {
        setMutatingId(null);
      }
    },
    [dismissReasons, loadFindings],
  );

  const handleReopen = useCallback(
    async (findingId: number) => {
      setMutatingId(findingId);
      setError(null);
      try {
        await reopenMusicAuditFinding(findingId);
        await loadFindings();
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Unable to reopen finding');
      } finally {
        setMutatingId(null);
      }
    },
    [loadFindings],
  );

  const toggleExpand = (id: number) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const [stagedAnomalies, setStagedAnomalies] = useState<StagedAnomalyItem[]>(() => getStagedAnomalies());
  useEffect(() => subscribeStagedAnomalies(() => setStagedAnomalies(getStagedAnomalies())), []);
  const stagedIds = new Set(stagedAnomalies.map((x) => x.id));
  const rawItems = data?.items ?? [];
  const items = statusFilter === 'open' ? rawItems.filter((f) => !stagedIds.has(f.id)) : rawItems;
  const counts = data?.counts;
  const openCount = counts?.by_status.open ?? 0;
  const dismissedCount = counts?.by_status.dismissed ?? 0;
  const highCount = counts?.by_severity.HIGH ?? 0;
  const mediumCount = counts?.by_severity.MEDIUM ?? 0;
  const lowCount = counts?.by_severity.LOW ?? 0;

  const openPageItems = items.filter((f) => f.status === 'open');
  const allPageSelected =
    openPageItems.length > 0 && openPageItems.every((f) => selectedMap.has(f.id));

  const toggleSelectFinding = (finding: MusicAuditFindingRecord) => {
    setSelectedMap((prev) => {
      const next = new Map(prev);
      if (next.has(finding.id)) next.delete(finding.id);
      else next.set(finding.id, finding);
      return next;
    });
  };

  const toggleSelectPage = () => {
    setSelectedMap((prev) => {
      const next = new Map(prev);
      if (allPageSelected) {
        for (const f of openPageItems) next.delete(f.id);
      } else {
        for (const f of openPageItems) next.set(f.id, f);
      }
      return next;
    });
  };

  const handleSelectAllMatching = async () => {
    setSelectingAll(true);
    setError(null);
    try {
      const next = new Map<number, MusicAuditFindingRecord>();
      const totalPages = Math.max(1, data?.total_pages ?? 1);
      for (let p = 1; p <= totalPages; p++) {
        const res =
          p === page && data
            ? data
            : await fetchMusicAuditFindings({
                status: 'open',
                severity: severityFilter,
                code: codeFilter,
                q: debouncedSearch,
                page: p,
                pageSize: 50,
              });
        for (const f of res.items) {
          if (f.status === 'open' && !stagedIds.has(f.id)) {
            next.set(f.id, f);
          }
        }
      }
      setSelectedMap(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to select all findings');
    } finally {
      setSelectingAll(false);
    }
  };

  const handleSelectHighConfidence = () => {
    const next = new Map<number, MusicAuditFindingRecord>();
    for (const f of items) {
      if (
        f.status === 'open' &&
        (f.severity === 'HIGH' ||
          f.detector_code === 'SINGLE_ARTIST_AA_MISMATCH' ||
          f.detector_code === 'CATALOG_OR_DATE_IN_AA')
      ) {
        next.set(f.id, f);
      }
    }
    setSelectedMap(next);
  };

  const handleQueueSelected = () => {
    const picked = Array.from(selectedMap.values());
    if (picked.length === 0) return;
    setError(null);
    const updated = addStagedAnomalies(
      picked.map((f) => ({
        id: f.id,
        detector_code: f.detector_code,
        severity: f.severity,
        summary: f.summary,
        folder_rel_path: f.folder_rel_path ?? null,
      })),
    );
    setStagedAnomalies(updated);
    setSelectedMap(new Map());
    setApplyStatusMessage(
      `Queued ${picked.length} anomaly fix(es) to Apply Batch (${updated.length} total waiting in Apply Batch).`,
    );
  };

  const handleApplySelected = async () => {
    const picked = Array.from(selectedMap.values());
    if (picked.length === 0) return;
    setApplyingSelected(true);
    setError(null);
    setApplyStatusMessage(`Starting tag update batch for ${picked.length} finding(s)...`);
    try {
      const res = await applyMusicFindings({
        finding_ids: picked.map((f) => f.id),
        trigger_jellyfin_refresh: true,
        strip_mb_ids: true,
      });
      window.dispatchEvent(new Event('mm:music-batch-started'));
      setSelectedMap(new Map());
      setApplyStatusMessage(
        `Batch #${res.batch_id} started for ${picked.length} finding(s). Writing tags...`,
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
          setApplyStatusMessage(
            `Batch #${res.batch_id} ${status.status}: ${ok} updated, ${skip} skipped, ${fail} failed (${total} track(s))${jf}.`,
          );
          break;
        }
        setApplyStatusMessage(
          `Batch #${res.batch_id} running: ${done}/${total} tracks${pct} (${ok} updated, ${skip} skipped, ${fail} failed)...`,
        );
      }
      await loadFindings();
      onFindingsApplied?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to apply selected anomaly fixes');
    } finally {
      setApplyingSelected(false);
    }
  };

  return (
    <section aria-label="Music Library Anomaly Auditor" className="space-y-6">
      {/* Section Header */}
      <div className="flex flex-wrap items-end justify-between gap-4 border-b border-border pb-4">
        <div className="space-y-1">
          <h2 className="text-[18px] font-semibold tracking-tight text-foreground">
            Library Anomaly Auditor
          </h2>
          <p className="text-[13px] text-muted-foreground max-w-[72ch]">
            Diagnostic sweep across folder sovereignty, split singles, catalog leaks, shattered box sets, and AppleDouble headers.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          {stagedAnomalies.length > 0 && (
            <span className="fluent-tabular text-[12px] font-medium text-[var(--fluent-accent)] whitespace-nowrap">
              {stagedAnomalies.length} queued in Apply Batch
            </span>
          )}
          {lastRun && (
            <span className="fluent-tabular text-[12px] text-muted-foreground whitespace-nowrap">
              {lastRun.elapsed_ms.toFixed(1)} ms · {lastRun.total_open} open
            </span>
          )}
          <button
            type="button"
            onClick={() => {
              if (selectedIds.size > 0) setSelectedMap(new Map());
              else void handleSelectAllMatching();
            }}
            disabled={(openCount === 0 && selectedIds.size === 0) || selectingAll || applyingSelected}
            className="fluent-btn-secondary h-[34px] px-3 text-[12px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap cursor-pointer disabled:opacity-45"
          >
            {selectedIds.size > 0 ? (
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <CheckCheck className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <span>
              {selectingAll
                ? 'Selecting...'
                : selectedIds.size > 0
                  ? `Clear (${selectedIds.size})`
                  : `Select All (${data?.total ?? openCount})`}
            </span>
          </button>
          <button
            type="button"
            onClick={() => void handleApplySelected()}
            disabled={selectedIds.size === 0 || applyingSelected}
            className="fluent-btn-primary h-[34px] px-3.5 text-[12px] inline-flex items-center gap-1.5 whitespace-nowrap cursor-pointer disabled:opacity-45"
          >
            <Play className="h-3.5 w-3.5" aria-hidden="true" />
            <span>
              {applyingSelected ? 'Applying...' : `Apply Tags (${selectedIds.size})`}
            </span>
          </button>
          <button
            type="button"
            onClick={() => void handleRunAudit()}
            disabled={running}
            className="fluent-btn-secondary h-[34px] px-3 text-[12px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap cursor-pointer disabled:opacity-50"
          >
            <RefreshCw
              className={cn('h-3.5 w-3.5', running && 'animate-spin')}
              aria-hidden="true"
            />
            <span>{running ? 'Running Audit…' : 'Run Anomaly Audit'}</span>
          </button>
        </div>
      </div>

      {applyStatusMessage && (
        <div
          role="status"
          className="fluent-card px-4 py-2.5 text-[13px] text-[var(--fluent-success)] flex items-center justify-between gap-2"
        >
          <span>{applyStatusMessage}</span>
          <button
            type="button"
            onClick={() => setApplyStatusMessage(null)}
            className="text-muted-foreground hover:text-foreground cursor-pointer"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 border border-danger-border bg-danger-surface px-4 py-2.5 text-[13px] text-danger"
        >
          <span>{error}</span>
          <button
            type="button"
            onClick={() => void loadFindings()}
            className="border border-danger-border px-3 py-1 text-[12px] font-medium hover:bg-background cursor-pointer"
          >
            Retry
          </button>
        </div>
      )}

      {/* 4-Column Severity & Dismissal KPI Strip */}
      <div className="archival-card grid grid-cols-2 bg-surface sm:grid-cols-4 divide-y sm:divide-y-0 sm:divide-x divide-border-side">
        <button
          type="button"
          onClick={() => {
            setStatusFilter('open');
            setSeverityFilter((prev) => (prev === 'HIGH' ? 'ALL' : 'HIGH'));
            setPage(1);
          }}
          className={cn(
            'px-4 py-3 text-left space-y-0.5 transition-colors cursor-pointer hover:bg-background/60',
            statusFilter === 'open' && severityFilter === 'HIGH' && 'bg-background',
          )}
        >
          <p className="text-[12px] text-muted-foreground">High Severity</p>
          <p className="font-mono text-[18px] font-medium tabular-nums text-danger">
            {highCount.toLocaleString()}
          </p>
          <p className="text-[11px] text-muted-foreground">Attribution, splits &amp; box sets</p>
        </button>

        <button
          type="button"
          onClick={() => {
            setStatusFilter('open');
            setSeverityFilter((prev) => (prev === 'MEDIUM' ? 'ALL' : 'MEDIUM'));
            setPage(1);
          }}
          className={cn(
            'px-4 py-3 text-left space-y-0.5 transition-colors cursor-pointer hover:bg-background/60',
            statusFilter === 'open' && severityFilter === 'MEDIUM' && 'bg-background',
          )}
        >
          <p className="text-[12px] text-muted-foreground">Medium Severity</p>
          <p className="font-mono text-[18px] font-medium tabular-nums text-warning">
            {mediumCount.toLocaleString()}
          </p>
          <p className="text-[11px] text-muted-foreground">VA splits, cross-folder &amp; drift</p>
        </button>

        <button
          type="button"
          onClick={() => {
            setStatusFilter('open');
            setSeverityFilter((prev) => (prev === 'LOW' ? 'ALL' : 'LOW'));
            setPage(1);
          }}
          className={cn(
            'px-4 py-3 text-left space-y-0.5 transition-colors cursor-pointer hover:bg-background/60',
            statusFilter === 'open' && severityFilter === 'LOW' && 'bg-background',
          )}
        >
          <p className="text-[12px] text-muted-foreground">Low Severity</p>
          <p className="font-mono text-[18px] font-medium tabular-nums text-foreground">
            {lowCount.toLocaleString()}
          </p>
          <p className="text-[11px] text-muted-foreground">AppleDouble ._* &amp; corrupt files</p>
        </button>

        <button
          type="button"
          onClick={() => {
            setStatusFilter((prev) => (prev === 'dismissed' ? 'open' : 'dismissed'));
            setSeverityFilter('ALL');
            setPage(1);
          }}
          className={cn(
            'px-4 py-3 text-left space-y-0.5 transition-colors cursor-pointer hover:bg-background/60',
            statusFilter === 'dismissed' && 'bg-background',
          )}
        >
          <p className="text-[12px] text-muted-foreground">Dismissed Exceptions</p>
          <p className="font-mono text-[18px] font-medium tabular-nums text-foreground">
            {dismissedCount.toLocaleString()}
          </p>
          <p className="text-[11px] text-muted-foreground">Fingerprint-pinned across runs</p>
        </button>
      </div>

      {/* Filter Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          {/* Status tabs */}
          <div
            role="tablist"
            aria-label="Finding status filter"
            className="inline-flex items-center border border-border-side bg-surface p-0.5 gap-0.5"
          >
            {(
              [
                {value: 'open', label: 'Open', count: openCount},
                {value: 'dismissed', label: 'Dismissed', count: dismissedCount},
                {value: 'all', label: 'All', count: openCount + dismissedCount},
              ] as const
            ).map((tab) => {
              const active = statusFilter === tab.value;
              return (
                <button
                  key={tab.value}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => {
                    setStatusFilter(tab.value);
                    setPage(1);
                  }}
                  className={cn(
                    'archival-tab-transition inline-flex items-baseline gap-1.5 px-2.5 py-1.5 text-[12px] whitespace-nowrap cursor-pointer',
                    active
                      ? 'bg-background font-medium text-foreground'
                      : 'text-muted-foreground hover:text-foreground',
                  )}
                >
                  <span>{tab.label}</span>
                  <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
                    {tab.count}
                  </span>
                </button>
              );
            })}
          </div>

          {/* Detector Code Select */}
          <label className="inline-flex items-center gap-2 text-[12px] text-muted-foreground">
            <span className="sr-only">Filter by detector code</span>
            <select
              aria-label="Filter by detector code"
              value={codeFilter}
              onChange={(e) => {
                setCodeFilter(e.target.value as DetectorCodeFilter);
                setPage(1);
              }}
              className="border border-border-side bg-background px-2.5 py-1.5 text-[12px] text-foreground cursor-pointer"
            >
              <option value="ALL">All Detectors ({openCount + (statusFilter === 'all' ? dismissedCount : 0)})</option>
              {ALL_DETECTOR_OPTIONS.map((code) => (
                <option key={code} value={code}>
                  {DETECTOR_LABELS[code]} ({counts?.by_code[code] ?? 0})
                </option>
              ))}
            </select>
          </label>

          {/* Severity tabs */}
          <div
            role="tablist"
            aria-label="Severity filter"
            className="inline-flex items-center border border-border-side bg-surface p-0.5 gap-0.5"
          >
            {(['ALL', 'HIGH', 'MEDIUM', 'LOW'] as const).map((sev) => {
              const active = severityFilter === sev;
              return (
                <button
                  key={sev}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => {
                    setSeverityFilter(sev);
                    setPage(1);
                  }}
                  className={cn(
                    'archival-tab-transition px-2.5 py-1.5 text-[12px] whitespace-nowrap cursor-pointer',
                    active
                      ? 'bg-background font-medium text-foreground'
                      : 'text-muted-foreground hover:text-foreground',
                  )}
                >
                  {sev === 'ALL' ? 'All Levels' : sev.charAt(0) + sev.slice(1).toLowerCase()}
                </button>
              );
            })}
          </div>
        </div>

        {/* Search */}
        <label className="relative flex-1 min-w-[200px] max-w-[320px]">
          <span className="sr-only">Search findings</span>
          <Search
            className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground"
            aria-hidden="true"
          />
          <input
            type="search"
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            placeholder="Search folder, artist, catalog ID…"
            className="w-full border border-border-side bg-background py-1.5 pl-8 pr-3 text-[13px] text-foreground placeholder:text-muted-foreground"
          />
        </label>
      </div>

      {/* Findings Table / Loading / Empty State */}
      {loading ? (
        <div className="space-y-2" aria-busy="true">
          {Array.from({length: 5}).map((_, i) => (
            <div key={i} className="archival-card h-[44px] bg-surface" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <div className="archival-card bg-surface px-6 py-10 text-center space-y-3">
          <p className="text-[14px] font-medium text-foreground">
            {openCount === 0 && dismissedCount === 0
              ? 'No anomaly findings recorded yet'
              : 'No findings match the current filter'}
          </p>
          <p className="text-[13px] text-muted-foreground max-w-[58ch] mx-auto">
            {openCount === 0 && dismissedCount === 0
              ? 'Run a folder scan first if your library is empty, then run the SQLite Anomaly Auditor to inspect attribution bleeds, split singles, shattered box sets, and corrupt headers.'
              : 'Clear active severity, detector, or search filters to view all recorded findings.'}
          </p>
          <div className="pt-1 flex flex-wrap items-center justify-center gap-3">
            {openCount === 0 && dismissedCount === 0 ? (
              <>
                <button
                  type="button"
                  onClick={() => void handleRunAudit()}
                  disabled={running}
                  className="border border-accent bg-accent px-4 py-2 text-[12px] font-medium text-accent-foreground hover:opacity-90 cursor-pointer disabled:opacity-50"
                >
                  {running ? 'Running Audit…' : 'Run Anomaly Audit'}
                </button>
                <button
                  type="button"
                  onClick={onTriggerScan}
                  className="border border-border bg-background px-3.5 py-2 text-[12px] font-medium text-foreground hover:border-border-strong cursor-pointer"
                >
                  Scan Music Root
                </button>
              </>
            ) : (
              <button
                type="button"
                onClick={() => {
                  setStatusFilter('open');
                  setSeverityFilter('ALL');
                  setCodeFilter('ALL');
                  setSearchInput('');
                  setPage(1);
                }}
                className="border border-border bg-background px-3.5 py-1.5 text-[12px] font-medium text-foreground hover:border-border-strong cursor-pointer"
              >
                Reset Filters
              </button>
            )}
          </div>
        </div>
      ) : (
        <div className="space-y-3">
          <div className="border border-border-side bg-background overflow-x-auto">
            <table className="w-full border-collapse text-left text-[13px]">
              <thead>
                <tr className="border-b border-border bg-surface text-[12px] text-muted-foreground">
                  <th className="py-2.5 pl-4 pr-3 font-medium">
                    <div className="inline-flex items-center gap-2">
                      <button
                        type="button"
                        role="checkbox"
                        aria-checked={allPageSelected}
                        aria-label="Select all findings on this page"
                        disabled={openPageItems.length === 0 || applyingSelected}
                        onClick={toggleSelectPage}
                        className={cn(
                          'h-4.5 w-4.5 rounded-[4px] border inline-flex items-center justify-center shrink-0 cursor-pointer disabled:opacity-30',
                          allPageSelected
                            ? 'bg-[var(--fluent-accent)] border-[var(--fluent-accent)] text-[var(--fluent-accent-fg)]'
                            : 'border-border-strong bg-transparent',
                        )}
                      >
                        {allPageSelected && <Check className="h-3 w-3" aria-hidden="true" />}
                      </button>
                      <span>Severity &amp; Detector</span>
                    </div>
                  </th>
                  <th className="py-2.5 px-3 font-medium">Finding &amp; Folder</th>
                  <th className="py-2.5 px-3 font-medium">Auto-Fix Proposal</th>
                  <th className="py-2.5 pl-3 pr-4 text-right font-medium">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {items.map((finding) => {
                  const isExpanded = expandedIds.has(finding.id);
                  const sev = severityMeta(finding.severity);
                  const diff = finding.proposed_diff || {};
                  const stripTags = Array.isArray(diff.strip_tags)
                    ? (diff.strip_tags as string[])
                    : [];
                  const aaDiff = diff.album_artist as
                    | {from?: unknown; to?: unknown}
                    | undefined;
                  const albDiff = diff.album as
                    | {from?: unknown; to?: unknown}
                    | undefined;
                  const affectedPaths = Array.isArray(finding.details?.affected_paths)
                    ? (finding.details.affected_paths as string[])
                    : [];

                  return (
                    <tr
                      key={finding.id}
                      className="align-top hover:bg-surface/60 transition-colors"
                    >
                      <td className="py-2.5 pl-4 pr-3 whitespace-nowrap">
                        <div className="flex items-start gap-2">
                          <button
                            type="button"
                            role="checkbox"
                            aria-checked={selectedIds.has(finding.id)}
                            aria-label={`Select finding ${finding.id}`}
                            disabled={finding.status !== 'open'}
                            onClick={() => toggleSelectFinding(finding)}
                            className={cn(
                              'mt-0.5 h-4.5 w-4.5 rounded-[4px] border inline-flex items-center justify-center shrink-0 cursor-pointer disabled:opacity-30',
                              selectedIds.has(finding.id)
                                ? 'bg-[var(--fluent-accent)] border-[var(--fluent-accent)] text-[var(--fluent-accent-fg)]'
                                : 'border-border-strong bg-transparent',
                            )}
                          >
                            {selectedIds.has(finding.id) && (
                              <Check className="h-3 w-3" aria-hidden="true" />
                            )}
                          </button>
                          <button
                            type="button"
                            onClick={() => toggleExpand(finding.id)}
                            aria-expanded={isExpanded}
                            aria-label={`Inspect diff for finding ${finding.id}`}
                            className="mt-0.5 text-muted-foreground hover:text-foreground cursor-pointer shrink-0"
                          >
                            {isExpanded ? (
                              <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                            ) : (
                              <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                            )}
                          </button>
                          <div className="space-y-0.5">
                            <div className="text-[12px]">
                              <span className={cn('font-medium', sev.toneClass)}>
                                {sev.label}
                              </span>
                              <span aria-hidden="true" className="text-muted-foreground">
                                {' '}
                                ·{' '}
                              </span>
                              <span className="text-foreground font-medium">
                                {DETECTOR_LABELS[finding.detector_code] || finding.detector_code}
                              </span>
                            </div>
                            <div className="font-mono text-[11px] text-muted-foreground">
                              {finding.detector_code}
                            </div>
                          </div>
                        </div>
                      </td>

                      <td className="py-2.5 px-3 min-w-[260px]">
                        <div className="space-y-1">
                          <div className="text-foreground">{finding.summary}</div>
                          {finding.folder_rel_path && (
                            <div className="font-mono text-[11px] text-muted-foreground break-all">
                              {finding.folder_rel_path}
                            </div>
                          )}
                          {finding.dismissed_reason && (
                            <div className="text-[12px] text-muted-foreground">
                              Dismissed note: {finding.dismissed_reason}
                            </div>
                          )}

                          {isExpanded && (
                            <div className="mt-2 border-t border-border pt-2.5 space-y-2 text-[12px]">
                              {aaDiff && (
                                <div className="flex flex-wrap items-baseline gap-2">
                                  <span className="text-muted-foreground w-24 shrink-0">
                                    Album Artist
                                  </span>
                                  <span className="font-mono text-danger line-through">
                                    {formatDiffValue(aaDiff.from)}
                                  </span>
                                  <span aria-hidden="true" className="text-muted-foreground">
                                    →
                                  </span>
                                  <span className="font-mono text-success font-medium">
                                    {formatDiffValue(aaDiff.to)}
                                  </span>
                                </div>
                              )}
                              {albDiff && (
                                <div className="flex flex-wrap items-baseline gap-2">
                                  <span className="text-muted-foreground w-24 shrink-0">
                                    Album Title
                                  </span>
                                  <span className="font-mono text-warning line-through">
                                    {formatDiffValue(albDiff.from)}
                                  </span>
                                  <span aria-hidden="true" className="text-muted-foreground">
                                    →
                                  </span>
                                  <span className="font-mono text-success font-medium">
                                    {formatDiffValue(albDiff.to)}
                                  </span>
                                </div>
                              )}
                              {stripTags.length > 0 && (
                                <div className="flex flex-wrap items-baseline gap-2">
                                  <span className="text-muted-foreground w-24 shrink-0">
                                    Strip Stale IDs
                                  </span>
                                  <span className="font-mono text-muted-foreground">
                                    {stripTags.join(', ')}
                                  </span>
                                </div>
                              )}
                              {typeof diff.consolidate_to_box_set_root === 'string' && (
                                <div className="flex flex-wrap items-baseline gap-2">
                                  <span className="text-muted-foreground w-24 shrink-0">
                                    Opt-In Target
                                  </span>
                                  <span className="font-mono text-foreground">
                                    {diff.consolidate_to_box_set_root}
                                  </span>
                                </div>
                              )}
                              {affectedPaths.length > 0 && (
                                <div className="space-y-0.5 pt-1">
                                  <div className="text-muted-foreground">
                                    Affected tracks ({affectedPaths.length}):
                                  </div>
                                  <ul className="space-y-0.5 font-mono text-[11px] text-muted-foreground max-h-[120px] overflow-y-auto">
                                    {affectedPaths.slice(0, 8).map((p) => (
                                      <li key={p} className="truncate">
                                        {p}
                                      </li>
                                    ))}
                                    {affectedPaths.length > 8 && (
                                      <li>…and {affectedPaths.length - 8} more</li>
                                    )}
                                  </ul>
                                </div>
                              )}

                              {finding.status === 'open' && (
                                <div className="flex flex-wrap items-center gap-2 pt-1">
                                  <input
                                    type="text"
                                    value={dismissReasons[finding.id] ?? ''}
                                    onChange={(e) =>
                                      setDismissReasons((prev) => ({
                                        ...prev,
                                        [finding.id]: e.target.value,
                                      }))
                                    }
                                    placeholder="Optional exception note (e.g. legit VA compilation)…"
                                    className="flex-1 min-w-[200px] border border-border-side bg-background px-2.5 py-1 text-[12px] text-foreground placeholder:text-muted-foreground"
                                  />
                                  <button
                                    type="button"
                                    onClick={() => void handleDismiss(finding.id)}
                                    disabled={mutatingId === finding.id}
                                    className="border border-border bg-surface px-2.5 py-1 text-[12px] font-medium text-foreground hover:border-border-strong cursor-pointer disabled:opacity-50"
                                  >
                                    Dismiss Exception
                                  </button>
                                </div>
                              )}
                            </div>
                          )}
                        </div>
                      </td>

                      <td className="py-2.5 px-3 min-w-[180px] text-[12px] text-foreground-secondary">
                        {summarizeProposal(finding)}
                      </td>

                      <td className="py-2.5 pl-3 pr-4 text-right whitespace-nowrap">
                        {finding.status === 'dismissed' ? (
                          <button
                            type="button"
                            onClick={() => void handleReopen(finding.id)}
                            disabled={mutatingId === finding.id}
                            className="inline-flex items-center gap-1.5 border border-border bg-background px-2.5 py-1 text-[12px] text-foreground hover:border-border-strong cursor-pointer disabled:opacity-50"
                          >
                            <RotateCcw className="h-3 w-3" aria-hidden="true" />
                            <span>Reopen</span>
                          </button>
                        ) : (
                          <button
                            type="button"
                            onClick={() => void handleDismiss(finding.id)}
                            disabled={mutatingId === finding.id}
                            className="inline-flex items-center gap-1.5 border border-border bg-background px-2.5 py-1 text-[12px] text-muted-foreground hover:text-foreground hover:border-border-strong cursor-pointer disabled:opacity-50"
                          >
                            <X className="h-3 w-3" aria-hidden="true" />
                            <span>Dismiss</span>
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Pagination */}
          {data && data.total_pages > 1 && (
            <div className="flex items-center justify-between text-[12px] text-muted-foreground">
              <span className="font-mono tabular-nums">
                Page {data.page} of {data.total_pages} · {data.total.toLocaleString()} total
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="border border-border bg-background px-3 py-1 text-foreground hover:border-border-strong cursor-pointer disabled:opacity-40"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={page >= data.total_pages}
                  onClick={() => setPage((p) => Math.min(data.total_pages, p + 1))}
                  className="border border-border bg-background px-3 py-1 text-foreground hover:border-border-strong cursor-pointer disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
