import {HardDrive, RefreshCw} from 'lucide-react';
import type {AuditSummary, ScanRunStatus} from '../lib/api';

interface EmptyArchiveStateProps {
  summary: AuditSummary | null;
  scanStatus: ScanRunStatus | null;
  onTriggerScan: () => void;
}

export function EmptyArchiveState({
  summary,
  scanStatus,
  onTriggerScan,
}: EmptyArchiveStateProps) {
  const isScanning = scanStatus?.status === 'running';
  const mounts = summary?.mounts ?? [];
  const hasAnyMount = mounts.some((m) => m.exists && m.readable);
  const completedZeroScan =
    summary?.last_scan_run?.status === 'completed' &&
    summary.total_tracks === 0;

  return (
    <section
      aria-label="Empty library archive state"
      className="border border-border bg-surface px-6 py-12 sm:px-10 sm:py-16"
    >
      <div className="mx-auto max-w-2xl space-y-6">
        <div className="space-y-2">
          <h2 className="text-[18px] font-medium tracking-tight text-foreground">
            {completedZeroScan
              ? 'No audio files discovered in mounted roots'
              : 'Archive awaiting first read-only scan'}
          </h2>
          <p className="text-[14px] leading-relaxed text-muted-foreground">
            {hasAnyMount
              ? 'Run a read-only scan to index embedded tags (.flac, .mp3, .m4a, .aac, .ogg, .wma, .dsf) into SQLite and surface split albums, missing Album Artist tags, and artist attribution duplicates.'
              : 'No mounted library directories are currently reachable at the configured read-only paths. Once deployed to Jellyserve with D:/Jellymedia/Music mounted at /music/jellyfin:ro, trigger a scan to populate real audit channels and blocks.'}
          </p>
        </div>

        {/* Configured read-only mounts table */}
        {mounts.length > 0 && (
          <div className="border-t border-border pt-5 space-y-2.5">
            <div className="flex items-center gap-2 text-[12px] font-medium text-muted-foreground">
              <HardDrive className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Configured Read-Only Mount Paths</span>
            </div>
            <div className="divide-y divide-border border border-border bg-background">
              {mounts.map((mount) => (
                <div
                  key={mount.label}
                  className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-[13px]"
                >
                  <div className="flex flex-wrap items-baseline gap-x-2.5">
                    <span className="font-medium text-foreground">
                      {mount.label}
                    </span>
                    <span className="font-mono text-[12px] text-muted-foreground">
                      {mount.path}
                    </span>
                  </div>
                  <span
                    className={
                      mount.exists && mount.readable
                        ? 'font-mono text-[12px] text-success'
                        : 'font-mono text-[12px] text-muted-foreground'
                    }
                  >
                    {mount.exists && mount.readable
                      ? 'Mounted (:ro)'
                      : 'Path not present'}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}

        <div className="flex flex-wrap items-center gap-4 pt-1">
          <button
            type="button"
            onClick={onTriggerScan}
            disabled={isScanning}
            className="inline-flex items-center gap-2 border border-accent bg-accent px-4 py-2 text-[13px] font-medium text-accent-foreground transition-opacity hover:opacity-90 disabled:opacity-60 cursor-pointer"
          >
            <RefreshCw
              className={isScanning ? 'h-3.5 w-3.5 animate-spin' : 'h-3.5 w-3.5'}
              aria-hidden="true"
            />
            <span>{isScanning ? 'Scanning…' : 'Run Read-Only Scan'}</span>
          </button>
          <span className="text-[12px] text-muted-foreground">
            Pass 1 invariant: zero writes, renames, or tag mutations
          </span>
        </div>
      </div>
    </section>
  );
}
