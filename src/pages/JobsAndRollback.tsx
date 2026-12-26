import {
  Activity,
  HardDrive,
  Music2,
  RefreshCw,
  RotateCcw,
  Trash2,
  XCircle,
} from 'lucide-react';
import {useCallback, useEffect, useMemo, useState} from 'react';
import {
  cancelVideoJob,
  deleteVideoJobBackup,
  fetchMusicRollbackBatches,
  fetchVideoJobs,
  rollbackMusicBatch,
  rollbackVideoJob,
  type MusicRollbackBatchRecord,
  type VideoJobRecord,
} from '../lib/api';
import {cn} from '../lib/utils';
import {FluentProgressBar, FluentStatusBadge} from '../components/FluentControls';

export interface JobsAndRollbackProps {
  onRefreshSystemInfo: () => void;
  onNotify: (message: string, tone?: 'success' | 'danger' | 'info') => void;
}

const PIPELINE_STAGES = ['remuxing', 'verifying', 'swapping', 'notifying'] as const;

function formatGb(bytes?: number | null): string {
  if (!bytes || bytes <= 0) return '0.00 GB';
  return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
}

function formatEta(seconds?: number | null): string {
  if (seconds === null || seconds === undefined || seconds < 0) return '—';
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  if (mins > 0) return `${mins}m ${secs}s`;
  return `${secs}s`;
}

function jobTone(status: VideoJobRecord['status']): 'success' | 'warning' | 'danger' | 'info' | 'neutral' {
  if (status === 'completed') return 'success';
  if (status === 'running') return 'info';
  if (status === 'queued') return 'warning';
  if (status === 'failed') return 'danger';
  return 'neutral';
}

export function JobsAndRollback({
  onRefreshSystemInfo,
  onNotify,
}: JobsAndRollbackProps) {
  const [jobs, setJobs] = useState<VideoJobRecord[]>([]);
  const [musicBatches, setMusicBatches] = useState<MusicRollbackBatchRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyJobId, setBusyJobId] = useState<number | null>(null);
  const [autoWipeBackups, setAutoWipeBackups] = useState(false);
  const [purgingAll, setPurgingAll] = useState(false);
  const [busyMusicBatchId, setBusyMusicBatchId] = useState<number | null>(null);

  const loadAll = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const [jobsRes, musicRes] = await Promise.all([
        fetchVideoJobs(),
        fetchMusicRollbackBatches(40).catch(() => ({items: [], total: 0})),
      ]);
      setJobs(jobsRes.items);
      setMusicBatches(musicRes.items);
    } catch (err) {
      if (!silent) {
        onNotify(err instanceof Error ? err.message : 'Unable to load job queues', 'danger');
      }
    } finally {
      if (!silent) setLoading(false);
    }
  }, [onNotify]);

  // Initial load + 1-second non-blocking polling for live FFmpeg telemetry
  useEffect(() => {
    void loadAll(false);
    const timer = window.setInterval(() => {
      void loadAll(true);
    }, 1000);
    useEffect(() => {
    fetch('/api/video/backups/prefs')
      .then((r) => (r.ok ? r.json() : null))
      .then((d: {auto_wipe_backup_after_swap?: boolean} | null) => {
        if (d) setAutoWipeBackups(Boolean(d.auto_wipe_backup_after_swap));
      })
      .catch(() => {});
  }, []);

  const handleToggleAutoWipe = async () => {
    const next = !autoWipeBackups;
    try {
      const r = await fetch('/api/video/backups/prefs', {
        method: 'PUT',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({auto_wipe_backup_after_swap: next}),
      });
      if (!r.ok) throw new Error(`Request failed (${r.status})`);
      setAutoWipeBackups(next);
      onNotify(
        next
          ? 'Auto-wipe enabled: verified Movie/TV swap backups on C: will delete right after swap'
          : 'Auto-wipe disabled: Movie/TV swap backups will be kept on C: until deleted',
        'info',
      );
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Unable to update backup preference', 'danger');
    }
  };

  const handlePurgeAllBackups = async () => {
    if (backupJobs.length === 0 || purgingAll) return;
    setPurgingAll(true);
    try {
      const r = await fetch('/api/video/backups/purge', {method: 'DELETE'});
      if (!r.ok) throw new Error(`Purge failed (${r.status})`);
      const res = (await r.json()) as {purged_count: number; reclaimed_bytes: number};
      onNotify(
        `Wiped ${res.purged_count} swap backup(s) (${formatGb(res.reclaimed_bytes)} reclaimed on C:)`,
        'success',
      );
      await loadAll(true);
      onRefreshSystemInfo();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed to wipe backups', 'danger');
    } finally {
      setPurgingAll(false);
    }
  };

  return () => window.clearInterval(timer);
  }, [loadAll]);

  const handleCancelJob = async (jobId: number) => {
    setBusyJobId(jobId);
    try {
      await cancelVideoJob(jobId);
      onNotify(`Cancelled video job #${jobId}`, 'info');
      await loadAll(true);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Unable to cancel job', 'danger');
    } finally {
      setBusyJobId(null);
    }
  };

  const handleRollbackVideo = async (jobId: number) => {
    setBusyJobId(jobId);
    try {
      await rollbackVideoJob(jobId);
      onNotify(`Rolled back video job #${jobId} to original file`, 'success');
      await loadAll(true);
      onRefreshSystemInfo();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Rollback failed', 'danger');
    } finally {
      setBusyJobId(null);
    }
  };

  const handleDeleteBackup = async (jobId: number) => {
    setBusyJobId(jobId);
    try {
      const res = await deleteVideoJobBackup(jobId);
      onNotify(
        `Deleted staging backup (${formatGb(res.reclaimed_bytes)} reclaimed)`,
        'success',
      );
      await loadAll(true);
      onRefreshSystemInfo();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed to delete backup', 'danger');
    } finally {
      setBusyJobId(null);
    }
  };

  const handleRollbackMusic = async (batchId: number) => {
    setBusyMusicBatchId(batchId);
    try {
      const res = await rollbackMusicBatch(batchId);
      onNotify(
        `Rolled back music batch #${batchId} (${res.restored_items} track(s) restored)`,
        'success',
      );
      await loadAll(true);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Music rollback failed', 'danger');
    } finally {
      setBusyMusicBatchId(null);
    }
  };

  const backupJobs = useMemo(
    () => jobs.filter((j) => j.backup_exists && j.backup_path),
    [jobs],
  );
  const reclaimableBytes = useMemo(
    () => backupJobs.reduce((acc, j) => acc + (j.backup_size_bytes || 0), 0),
    [backupJobs],
  );

  useEffect(() => {
    fetch('/api/video/backups/prefs')
      .then((r) => (r.ok ? r.json() : null))
      .then((d: {auto_wipe_backup_after_swap?: boolean} | null) => {
        if (d) setAutoWipeBackups(Boolean(d.auto_wipe_backup_after_swap));
      })
      .catch(() => {});
  }, []);

  const handleToggleAutoWipe = async () => {
    const next = !autoWipeBackups;
    try {
      const r = await fetch('/api/video/backups/prefs', {
        method: 'PUT',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({auto_wipe_backup_after_swap: next}),
      });
      if (!r.ok) throw new Error(`Request failed (${r.status})`);
      setAutoWipeBackups(next);
      onNotify(
        next
          ? 'Auto-wipe enabled: verified Movie/TV swap backups on C: will delete right after swap'
          : 'Auto-wipe disabled: Movie/TV swap backups will be kept on C: until deleted',
        'info',
      );
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Unable to update backup preference', 'danger');
    }
  };

  const handlePurgeAllBackups = async () => {
    if (backupJobs.length === 0 || purgingAll) return;
    setPurgingAll(true);
    try {
      const r = await fetch('/api/video/backups/purge', {method: 'DELETE'});
      if (!r.ok) throw new Error(`Purge failed (${r.status})`);
      const res = (await r.json()) as {purged_count: number; reclaimed_bytes: number};
      onNotify(
        `Wiped ${res.purged_count} swap backup(s) (${formatGb(res.reclaimed_bytes)} reclaimed on C:)`,
        'success',
      );
      await loadAll(true);
      onRefreshSystemInfo();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed to wipe backups', 'danger');
    } finally {
      setPurgingAll(false);
    }
  };

  return (
    <section aria-label="Jobs and Rollback workspace" className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[22px] font-semibold tracking-tight text-foreground">
            Jobs &amp; Rollback
          </h1>
          <p className="text-[13px] text-muted-foreground mt-0.5">
            Live FFmpeg remux queue, reclaimable staging backups on C:, and Music rollback batches.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void handleToggleAutoWipe()}
            className={cn(
              'h-[34px] px-3 text-[12px] font-medium inline-flex items-center gap-1.5 cursor-pointer border',
              autoWipeBackups
                ? 'border-warning bg-warning/15 text-warning'
                : 'fluent-btn-secondary',
            )}
            title="Automatically delete C: staging backup right after a verified Movie/TV swap to D:"
          >
            <span>{autoWipeBackups ? 'Auto-Wipe Swap Backups: ON' : 'Auto-Wipe Swap Backups: OFF'}</span>
          </button>
          {backupJobs.length > 0 && (
            <button
              type="button"
              disabled={purgingAll}
              onClick={() => void handlePurgeAllBackups()}
              className="h-[34px] px-3 text-[12px] font-medium inline-flex items-center gap-1.5 cursor-pointer border border-danger-border bg-danger-surface text-danger hover:opacity-90 disabled:opacity-50"
            >
              <span>
                {purgingAll
                  ? 'Wiping...'
                  : `Wipe All Backups (${backupJobs.length} | ${formatGb(reclaimableBytes)})`}
              </span>
            </button>
          )}
          <button
            type="button"
            onClick={() => void loadAll(false)}
            className="fluent-btn-secondary h-[34px] px-3 text-[12px] font-medium inline-flex items-center gap-1.5 cursor-pointer"
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {/* Live FFmpeg Queue */}
      <div className="fluent-card overflow-hidden">
        <div className="px-4 py-3 border-b border-border flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Activity className="h-4 w-4 text-[var(--fluent-accent)]" aria-hidden="true" />
            <h2 className="text-[14px] font-semibold text-foreground">Live FFmpeg Queue</h2>
          </div>
          <span className="fluent-tabular text-[12px] text-muted-foreground">
            {jobs.length} job{jobs.length === 1 ? '' : 's'}
          </span>
        </div>

        {loading && jobs.length === 0 ? (
          <div className="p-6 text-[13px] text-muted-foreground">Loading video jobs…</div>
        ) : jobs.length === 0 ? (
          <div className="px-4 py-8 text-center text-[13px] text-muted-foreground">
            No video remux or transcode jobs queued yet.
          </div>
        ) : (
          <div className="divide-y divide-border">
            {jobs.map((job) => {
              const activeStage = (job.stage || job.status || '').toLowerCase();
              const isActive = job.status === 'running' || job.status === 'queued';
              const busy = busyJobId === job.id;
              useEffect(() => {
    fetch('/api/video/backups/prefs')
      .then((r) => (r.ok ? r.json() : null))
      .then((d: {auto_wipe_backup_after_swap?: boolean} | null) => {
        if (d) setAutoWipeBackups(Boolean(d.auto_wipe_backup_after_swap));
      })
      .catch(() => {});
  }, []);

  const handleToggleAutoWipe = async () => {
    const next = !autoWipeBackups;
    try {
      const r = await fetch('/api/video/backups/prefs', {
        method: 'PUT',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({auto_wipe_backup_after_swap: next}),
      });
      if (!r.ok) throw new Error(`Request failed (${r.status})`);
      setAutoWipeBackups(next);
      onNotify(
        next
          ? 'Auto-wipe enabled: verified Movie/TV swap backups on C: will delete right after swap'
          : 'Auto-wipe disabled: Movie/TV swap backups will be kept on C: until deleted',
        'info',
      );
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Unable to update backup preference', 'danger');
    }
  };

  const handlePurgeAllBackups = async () => {
    if (backupJobs.length === 0 || purgingAll) return;
    setPurgingAll(true);
    try {
      const r = await fetch('/api/video/backups/purge', {method: 'DELETE'});
      if (!r.ok) throw new Error(`Purge failed (${r.status})`);
      const res = (await r.json()) as {purged_count: number; reclaimed_bytes: number};
      onNotify(
        `Wiped ${res.purged_count} swap backup(s) (${formatGb(res.reclaimed_bytes)} reclaimed on C:)`,
        'success',
      );
      await loadAll(true);
      onRefreshSystemInfo();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed to wipe backups', 'danger');
    } finally {
      setPurgingAll(false);
    }
  };

  return (
                <div key={job.id} className="p-4 space-y-3">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 space-y-0.5">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="fluent-tabular text-[12px] text-muted-foreground">
                          #{job.id}
                        </span>
                        <span className="text-[14px] font-medium text-foreground">
                          {job.video_title || `Video #${job.video_file_id}`}
                        </span>
                        <FluentStatusBadge tone={jobTone(job.status)}>
                          {job.status}
                        </FluentStatusBadge>
                      </div>
                      <p className="text-[11px] font-mono text-muted-foreground truncate max-w-[680px]">
                        Staging: {job.staging_temp_path || job.source_path || '/staging/work'}
                      </p>
                    </div>

                    <div className="flex items-center gap-2 shrink-0">
                      {job.can_cancel && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleCancelJob(job.id)}
                          className="fluent-btn-secondary h-[30px] px-2.5 text-[12px] text-[var(--fluent-danger)] inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                        >
                          <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Cancel</span>
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Stage Pipeline Indicators */}
                  <div className="flex flex-wrap items-center gap-2 text-[11px]">
                    {PIPELINE_STAGES.map((stageName, idx) => {
                      const current = activeStage.includes(stageName);
                      const done =
                        job.status === 'completed' ||
                        PIPELINE_STAGES.findIndex((s) => activeStage.includes(s)) > idx;
                      useEffect(() => {
    fetch('/api/video/backups/prefs')
      .then((r) => (r.ok ? r.json() : null))
      .then((d: {auto_wipe_backup_after_swap?: boolean} | null) => {
        if (d) setAutoWipeBackups(Boolean(d.auto_wipe_backup_after_swap));
      })
      .catch(() => {});
  }, []);

  const handleToggleAutoWipe = async () => {
    const next = !autoWipeBackups;
    try {
      const r = await fetch('/api/video/backups/prefs', {
        method: 'PUT',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({auto_wipe_backup_after_swap: next}),
      });
      if (!r.ok) throw new Error(`Request failed (${r.status})`);
      setAutoWipeBackups(next);
      onNotify(
        next
          ? 'Auto-wipe enabled: verified Movie/TV swap backups on C: will delete right after swap'
          : 'Auto-wipe disabled: Movie/TV swap backups will be kept on C: until deleted',
        'info',
      );
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Unable to update backup preference', 'danger');
    }
  };

  const handlePurgeAllBackups = async () => {
    if (backupJobs.length === 0 || purgingAll) return;
    setPurgingAll(true);
    try {
      const r = await fetch('/api/video/backups/purge', {method: 'DELETE'});
      if (!r.ok) throw new Error(`Purge failed (${r.status})`);
      const res = (await r.json()) as {purged_count: number; reclaimed_bytes: number};
      onNotify(
        `Wiped ${res.purged_count} swap backup(s) (${formatGb(res.reclaimed_bytes)} reclaimed on C:)`,
        'success',
      );
      await loadAll(true);
      onRefreshSystemInfo();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed to wipe backups', 'danger');
    } finally {
      setPurgingAll(false);
    }
  };

  return (
                        <span
                          key={stageName}
                          className={cn(
                            'inline-flex items-center gap-1.5 capitalize',
                            current
                              ? 'text-[var(--fluent-accent)] font-semibold'
                              : done
                                ? 'text-[var(--fluent-success)]'
                                : 'text-muted-foreground',
                          )}
                        >
                          <span>{stageName}</span>
                          {idx < PIPELINE_STAGES.length - 1 && (
                            <span aria-hidden="true" className="text-border-strong">
                              -&gt;
                            </span>
                          )}
                        </span>
                      );
                    })}
                  </div>

                  <div className="space-y-1.5">
                    <FluentProgressBar
                      value={job.progress_pct}
                      indeterminate={job.status === 'queued'}
                      tone={
                        job.status === 'completed'
                          ? 'success'
                          : job.status === 'failed'
                            ? 'danger'
                            : 'info'
                      }
                    />
                    <div className="flex flex-wrap items-center justify-between gap-3 text-[11px] text-muted-foreground fluent-tabular">
                      <span>{Math.round(job.progress_pct)}%</span>
                      <span>
                        FPS: {job.fps !== null ? job.fps.toFixed(1) : '—'} · Speed:{' '}
                        {job.speed || '—'} · ETA: {formatEta(job.eta_seconds ?? job.eta_sec)}
                      </span>
                    </div>
                  </div>

                  {job.error_message && !isActive && (
                    <p className="text-[12px] text-[var(--fluent-danger)]">{job.error_message}</p>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Staging Backups (/staging/backups) */}
      <div className="fluent-card overflow-hidden">
        <div className="px-4 py-3 border-b border-border flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <HardDrive className="h-4 w-4 text-[var(--fluent-warning)]" aria-hidden="true" />
            <h2 className="text-[14px] font-semibold text-foreground">
              Staging Backups (/staging/backups)
            </h2>
          </div>
          <span className="fluent-tabular text-[12px] text-muted-foreground">
            {backupJobs.length} backup{backupJobs.length === 1 ? '' : 's'} ·{' '}
            <strong className="text-foreground">{formatGb(reclaimableBytes)}</strong> reclaimable on C:
          </span>
        </div>

        {backupJobs.length === 0 ? (
          <div className="px-4 py-6 text-center text-[13px] text-muted-foreground">
            No `.orig` staging backups are currently holding space on C:.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-[13px]">
              <thead>
                <tr className="border-b border-border text-[12px] text-muted-foreground">
                  <th className="py-2.5 pl-4 pr-3 font-medium">Title / Backup Path</th>
                  <th className="py-2.5 px-3 text-right font-medium">Backup Size</th>
                  <th className="py-2.5 pl-3 pr-4 text-right font-medium">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {backupJobs.map((job) => {
                  const busy = busyJobId === job.id;
                  useEffect(() => {
    fetch('/api/video/backups/prefs')
      .then((r) => (r.ok ? r.json() : null))
      .then((d: {auto_wipe_backup_after_swap?: boolean} | null) => {
        if (d) setAutoWipeBackups(Boolean(d.auto_wipe_backup_after_swap));
      })
      .catch(() => {});
  }, []);

  const handleToggleAutoWipe = async () => {
    const next = !autoWipeBackups;
    try {
      const r = await fetch('/api/video/backups/prefs', {
        method: 'PUT',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({auto_wipe_backup_after_swap: next}),
      });
      if (!r.ok) throw new Error(`Request failed (${r.status})`);
      setAutoWipeBackups(next);
      onNotify(
        next
          ? 'Auto-wipe enabled: verified Movie/TV swap backups on C: will delete right after swap'
          : 'Auto-wipe disabled: Movie/TV swap backups will be kept on C: until deleted',
        'info',
      );
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Unable to update backup preference', 'danger');
    }
  };

  const handlePurgeAllBackups = async () => {
    if (backupJobs.length === 0 || purgingAll) return;
    setPurgingAll(true);
    try {
      const r = await fetch('/api/video/backups/purge', {method: 'DELETE'});
      if (!r.ok) throw new Error(`Purge failed (${r.status})`);
      const res = (await r.json()) as {purged_count: number; reclaimed_bytes: number};
      onNotify(
        `Wiped ${res.purged_count} swap backup(s) (${formatGb(res.reclaimed_bytes)} reclaimed on C:)`,
        'success',
      );
      await loadAll(true);
      onRefreshSystemInfo();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed to wipe backups', 'danger');
    } finally {
      setPurgingAll(false);
    }
  };

  return (
                    <tr key={`bk-${job.id}`} className="hover:bg-[var(--fluent-layer-1-hover)]">
                      <td className="py-2.5 pl-4 pr-3">
                        <div className="font-medium text-foreground">
                          {job.video_title || `Job #${job.id}`}
                        </div>
                        <div className="text-[11px] font-mono text-muted-foreground truncate max-w-[440px]">
                          {job.backup_path}
                        </div>
                      </td>
                      <td className="py-2.5 px-3 text-right fluent-tabular text-[12px] text-foreground whitespace-nowrap">
                        {formatGb(job.backup_size_bytes)}
                      </td>
                      <td className="py-2.5 pl-3 pr-4 text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-2">
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void handleRollbackVideo(job.id)}
                            className="fluent-btn-secondary h-[28px] px-2.5 text-[12px] inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                          >
                            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>Rollback</span>
                          </button>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void handleDeleteBackup(job.id)}
                            className="fluent-btn-secondary h-[28px] px-2.5 text-[12px] text-[var(--fluent-danger)] inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                          >
                            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>Delete Backup</span>
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Music Rollback History */}
      <div className="fluent-card overflow-hidden">
        <div className="px-4 py-3 border-b border-border flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Music2 className="h-4 w-4 text-[var(--fluent-success)]" aria-hidden="true" />
            <h2 className="text-[14px] font-semibold text-foreground">Music Rollback History</h2>
          </div>
          <span className="fluent-tabular text-[12px] text-muted-foreground">
            {musicBatches.length} batch{musicBatches.length === 1 ? '' : 'es'}
          </span>
        </div>

        {musicBatches.length === 0 ? (
          <div className="px-4 py-6 text-center text-[13px] text-muted-foreground">
            No applied Music metadata batches recorded yet.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-[13px]">
              <thead>
                <tr className="border-b border-border text-[12px] text-muted-foreground">
                  <th className="py-2.5 pl-4 pr-3 font-medium">Batch</th>
                  <th className="py-2.5 px-3 font-medium">Timestamp</th>
                  <th className="py-2.5 px-3 text-right font-medium">Tracks</th>
                  <th className="py-2.5 px-3 font-medium">Status</th>
                  <th className="py-2.5 pl-3 pr-4 text-right font-medium">Rollback</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {musicBatches.map((batch) => {
                  const canRollback =
                    batch.status !== 'rolled_back' && batch.status !== 'running';
                  const busy = busyMusicBatchId === batch.id;
                  useEffect(() => {
    fetch('/api/video/backups/prefs')
      .then((r) => (r.ok ? r.json() : null))
      .then((d: {auto_wipe_backup_after_swap?: boolean} | null) => {
        if (d) setAutoWipeBackups(Boolean(d.auto_wipe_backup_after_swap));
      })
      .catch(() => {});
  }, []);

  const handleToggleAutoWipe = async () => {
    const next = !autoWipeBackups;
    try {
      const r = await fetch('/api/video/backups/prefs', {
        method: 'PUT',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({auto_wipe_backup_after_swap: next}),
      });
      if (!r.ok) throw new Error(`Request failed (${r.status})`);
      setAutoWipeBackups(next);
      onNotify(
        next
          ? 'Auto-wipe enabled: verified Movie/TV swap backups on C: will delete right after swap'
          : 'Auto-wipe disabled: Movie/TV swap backups will be kept on C: until deleted',
        'info',
      );
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Unable to update backup preference', 'danger');
    }
  };

  const handlePurgeAllBackups = async () => {
    if (backupJobs.length === 0 || purgingAll) return;
    setPurgingAll(true);
    try {
      const r = await fetch('/api/video/backups/purge', {method: 'DELETE'});
      if (!r.ok) throw new Error(`Purge failed (${r.status})`);
      const res = (await r.json()) as {purged_count: number; reclaimed_bytes: number};
      onNotify(
        `Wiped ${res.purged_count} swap backup(s) (${formatGb(res.reclaimed_bytes)} reclaimed on C:)`,
        'success',
      );
      await loadAll(true);
      onRefreshSystemInfo();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed to wipe backups', 'danger');
    } finally {
      setPurgingAll(false);
    }
  };

  return (
                    <tr key={batch.id} className="hover:bg-[var(--fluent-layer-1-hover)]">
                      <td className="py-2.5 pl-4 pr-3 font-medium text-foreground">
                        #{batch.id}{' '}
                        {batch.description ? (
                          <span className="font-normal text-muted-foreground">
                            · {batch.description}
                          </span>
                        ) : null}
                      </td>
                      <td className="py-2.5 px-3 fluent-tabular text-[12px] text-muted-foreground whitespace-nowrap">
                        {batch.completed_at || batch.created_at || batch.started_at || '—'}
                      </td>
                      <td className="py-2.5 px-3 text-right fluent-tabular text-[12px] text-foreground">
                        {batch.succeeded_items}/{batch.total_items}
                      </td>
                      <td className="py-2.5 px-3">
                        <FluentStatusBadge
                          tone={
                            batch.status === 'completed'
                              ? 'success'
                              : batch.status === 'rolled_back'
                                ? 'neutral'
                                : 'warning'
                          }
                        >
                          {batch.status}
                        </FluentStatusBadge>
                      </td>
                      <td className="py-2.5 pl-3 pr-4 text-right whitespace-nowrap">
                        <button
                          type="button"
                          disabled={!canRollback || busy}
                          onClick={() => void handleRollbackMusic(batch.id)}
                          className="fluent-btn-secondary h-[28px] px-2.5 text-[12px] inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
                        >
                          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>{busy ? 'Restoring…' : 'Rollback'}</span>
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}
