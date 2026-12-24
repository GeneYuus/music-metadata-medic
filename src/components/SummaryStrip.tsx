import {motion} from 'motion/react';
import type {AuditSummary, FilterType, ScanRunStatus} from '../lib/api';
import {fadeVariants} from '../lib/motion';
import {cn, formatTimestamp} from '../lib/utils';

interface SummaryStripProps {
  summary: AuditSummary | null;
  scanStatus: ScanRunStatus | null;
  activeFilter: FilterType;
  onSelectFilter: (filter: FilterType) => void;
  loading: boolean;
}

export function SummaryStrip({
  summary,
  scanStatus,
  activeFilter,
  onSelectFilter,
  loading,
}: SummaryStripProps) {
  const isScanning = scanStatus?.status === 'running';
  const progressPct =
    isScanning && scanStatus && scanStatus.total_files > 0
      ? Math.min(
          100,
          Math.round((scanStatus.scanned_files / scanStatus.total_files) * 100),
        )
      : 0;

  const cards: Array<{
    key: FilterType;
    label: string;
    value: number;
    detail: string;
    emphasis: 'neutral' | 'warning' | 'danger';
  }> = [
    {
      key: 'all',
      label: 'Total Tracks',
      value: summary?.total_tracks ?? 0,
      detail: `${summary?.total_artists ?? 0} artists · ${summary?.total_albums ?? 0} albums`,
      emphasis: 'neutral',
    },
    {
      key: 'split_album',
      label: 'Split Albums',
      value: summary?.split_albums_count ?? 0,
      detail: '1–2 track folders or conflicting Album Artist',
      emphasis: (summary?.split_albums_count ?? 0) > 0 ? 'danger' : 'neutral',
    },
    {
      key: 'artist_duplicate',
      label: 'Duplicate Artist Variants',
      value: summary?.duplicate_artist_variants_count ?? 0,
      detail: `${summary?.duplicate_artist_groups_count ?? 0} artist groups with drift`,
      emphasis:
        (summary?.duplicate_artist_variants_count ?? 0) > 0
          ? 'warning'
          : 'neutral',
    },
    {
      key: 'missing_album_artist',
      label: 'Missing Album Artist',
      value: summary?.missing_album_artist_count ?? 0,
      detail: 'Blank or noisy guest-credit fallback',
      emphasis:
        (summary?.missing_album_artist_count ?? 0) > 0 ? 'warning' : 'neutral',
    },
  ];

  const lastScanText = summary?.last_scan_run?.completed_at
    ? `Last indexed ${formatTimestamp(summary.last_scan_run.completed_at)}`
    : 'No completed scan recorded';

  const mountText = (summary?.mounts ?? [])
    .map((m) => `${m.label}: ${m.exists ? 'mounted (:ro)' : 'absent'}`)
    .join(' · ');

  return (
    <section aria-label="Library audit counters" className="space-y-3.5">
      <div className="flex flex-col gap-1.5 sm:flex-row sm:items-baseline sm:justify-between">
        <div>
          <h1 className="text-[20px] font-medium tracking-[-0.02em] text-foreground">
            Library Audit Overview
          </h1>
          <p className="mt-0.5 text-[13px] text-muted-foreground">
            Read-only pass · Audio files are never modified, tagged, or moved
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[12px] font-mono tabular-nums text-muted-foreground">
          <span>{lastScanText}</span>
          {mountText && (
            <>
              <span aria-hidden="true">·</span>
              <span>{mountText}</span>
            </>
          )}
        </div>
      </div>

      {/* 4-column flat archival counter bar with 1px hairline borders & top-edge highlight */}
      <div className="archival-card grid grid-cols-1 bg-surface sm:grid-cols-2 lg:grid-cols-4 divide-y sm:divide-y-0 sm:divide-x divide-border-side">
        {cards.map((card) => {
          const isSelected = activeFilter === card.key;
          return (
            <button
              key={card.key}
              type="button"
              onClick={() => onSelectFilter(card.key)}
              aria-pressed={isSelected}
              className={cn(
                'group flex flex-col items-start justify-between px-4 py-3.5 text-left transition-colors cursor-pointer',
                isSelected
                  ? 'bg-background'
                  : 'bg-surface hover:bg-surface-elevated',
              )}
            >
              <span className="text-[12px] font-medium text-muted-foreground">
                {card.label}
              </span>
              {loading ? (
                <span className="mt-1.5 block h-7 w-20 bg-surface-elevated" />
              ) : (
                <span
                  className={cn(
                    'mt-1.5 font-mono text-[26px] font-medium leading-none tracking-tight tabular-nums',
                    card.emphasis === 'danger' && 'text-danger',
                    card.emphasis === 'warning' && 'text-warning',
                    card.emphasis === 'neutral' && 'text-foreground',
                  )}
                >
                  {card.value.toLocaleString()}
                </span>
              )}
              <span className="mt-2 text-[12px] tabular-nums text-muted-foreground">
                {card.detail}
              </span>
            </button>
          );
        })}
      </div>

      {/* Live scan progress rail — shown strictly while a scan is active */}
      {isScanning && scanStatus && (
        <motion.div
          variants={fadeVariants}
          initial="initial"
          animate="animate"
          className="archival-card bg-surface px-4 py-3"
          role="status"
          aria-live="polite"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 text-[12px]">
            <span className="font-medium text-foreground">
              Scanning read-only mount
              {scanStatus.current_root ? ` (${scanStatus.current_root})` : ''}
            </span>
            <span className="font-mono tabular-nums text-muted-foreground">
              {scanStatus.scanned_files.toLocaleString()} /{' '}
              {scanStatus.total_files.toLocaleString()} files
              {scanStatus.total_files > 0 ? ` (${progressPct}%)` : ''}
            </span>
          </div>
          <div className="mt-2 h-1 w-full bg-surface-elevated overflow-hidden">
            <div
              className="h-full bg-foreground transition-[width] duration-200"
              style={{
                width:
                  scanStatus.total_files > 0 ? `${progressPct}%` : '18%',
              }}
            />
          </div>
        </motion.div>
      )}
    </section>
  );
}
