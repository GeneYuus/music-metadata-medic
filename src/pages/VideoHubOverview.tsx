import {
  Check,
  Copy,
  Film,
  Play,
  RefreshCw,
  ScanSearch,
  Shield,
  SlidersHorizontal,
  Webhook,
} from 'lucide-react';
import {useCallback, useEffect, useMemo, useState} from 'react';
import {
  enqueueVideoJobs,
  fetchArrEvents,
  fetchVideoLibrary,
  patchRuntimeSettings,
  scanVideoLibraries,
  syncArrLibraries,
  type ArrWebhookEventRecord,
  type RuntimeSettingsRecord,
  type SystemInfoResponse,
  type VideoFileRecord,
} from '../lib/api';
import {cn} from '../lib/utils';
import {
  FluentExpander,
  FluentSegmentedControl,
  FluentStatusBadge,
  FluentToggleSwitch,
} from '../components/FluentControls';
import {MediaDropzone, type ActiveUploadProgress} from '../components/MediaDropzone';

type VideoFilterId =
  | 'ALL'
  | 'REMUX_AUDIO_ONLY'
  | 'FOREIGN'
  | 'REVIEW_REQUIRED'
  | 'VIDEO_TRANSCODE_NEEDED'
  | 'DIRECT_PLAY_READY';

export interface VideoHubOverviewProps {
  systemInfo: SystemInfoResponse | null;
  runtimeSettings: RuntimeSettingsRecord | null;
  searchQuery: string;
  uploading: boolean;
  uploadProgress: ActiveUploadProgress | null;
  refreshToken: number;
  onFilesSelected: (files: File[]) => void;
  onOpenPlanner: (video: VideoFileRecord) => void;
  onRuntimeSettingsUpdated: (next: RuntimeSettingsRecord) => void;
  onJobsChanged: () => void;
  onRefreshSystemInfo: () => void;
  onNotify: (message: string, tone?: 'success' | 'danger' | 'info') => void;
}

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '—';
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  return `${(bytes / 1024 ** 2).toFixed(0)} MB`;
}

function getResolutionHdr(video: VideoFileRecord): string {
  const vStream = video.streams.find((s) => s.codec_type === 'video');
  if (!vStream) return (video.video_codec || video.container || 'Video').toUpperCase();
  const res =
    vStream.height && vStream.height >= 2100
      ? '4K'
      : vStream.height && vStream.height >= 1000
        ? '1080p'
        : vStream.height && vStream.height >= 700
          ? '720p'
          : vStream.height
            ? `${vStream.height}p`
            : '';
  const hdr =
    vStream.color_transfer === 'smpte2084'
      ? 'HDR10'
      : vStream.color_transfer === 'arib-std-b67'
        ? 'HLG'
        : '';
  return [res, hdr, vStream.codec_name.toUpperCase()].filter(Boolean).join(' · ');
}

function getAudioSummary(video: VideoFileRecord): {before: string; after: string} {
  const audioStreams = video.streams.filter((s) => s.codec_type === 'audio');
  const before =
    audioStreams.length > 0
      ? audioStreams
          .slice(0, 2)
          .map((a) => `${a.codec_name.toUpperCase()}${a.channels ? ` ${a.channels}ch` : ''}`)
          .join(' + ')
      : 'No audio';
  if (video.roku_status === 'DIRECT_PLAY_READY') {
    return {before, after: 'Direct Play'};
  }
  if (video.is_foreign_film) {
    return {before, after: `${video.origin_lang.toUpperCase()} Protected + AC3/AAC`};
  }
  return {before, after: 'AC3 5.1 + AAC 2.0'};
}

function rokuStatusMeta(status: VideoFileRecord['roku_status']): {
  label: string;
  tone: 'success' | 'warning' | 'danger' | 'neutral';
} {
  if (status === 'DIRECT_PLAY_READY') return {label: 'Direct Play Ready', tone: 'success'};
  if (status === 'REMUX_AUDIO_ONLY') return {label: 'Needs Remux', tone: 'warning'};
  if (status === 'REVIEW_REQUIRED') return {label: 'Review Required', tone: 'warning'};
  return {label: 'Video Transcode', tone: 'danger'};
}

export function VideoHubOverview({
  systemInfo,
  runtimeSettings,
  searchQuery,
  uploading,
  uploadProgress,
  refreshToken,
  onFilesSelected,
  onOpenPlanner,
  onRuntimeSettingsUpdated,
  onJobsChanged,
  onRefreshSystemInfo,
  onNotify,
}: VideoHubOverviewProps) {
  const [videos, setVideos] = useState<VideoFileRecord[]>([]);
  const [counts, setCounts] = useState<{
    by_status: Record<string, number>;
    foreign_total: number;
  }>({by_status: {}, foreign_total: 0});
  const [events, setEvents] = useState<ArrWebhookEventRecord[]>([]);
  const [filter, setFilter] = useState<VideoFilterId>('ALL');
  const [selectedIds, setSelectedIds] = useState<Set<number>>(() => new Set());
  const [loading, setLoading] = useState(true);
  const [activeRemuxCount, setActiveRemuxCount] = useState(0);
  const [activeJobMap, setActiveJobMap] = useState(() => new Map<number, {status: string; stage: string}>());
  const [scanning, setScanning] = useState(false);
  const [syncingArr, setSyncingArr] = useState(false);
  const [queueingBatch, setQueueingBatch] = useState(false);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [libRes, evRes, jobsJson] = await Promise.all([
        fetchVideoLibrary({
          status:
            filter !== 'ALL' && filter !== 'FOREIGN' ? filter : undefined,
          foreign: filter === 'FOREIGN' ? true : undefined,
          q: searchQuery.startsWith('/') ? '' : searchQuery,
        }),
        fetchArrEvents(20).catch(() => ({items: [], total: 0})),
        fetch('/api/video/jobs', {cache: 'no-store'})
          .then((r) => (r.ok ? r.json() : {items: []}))
          .catch(() => ({items: []})),
      ]);
      const nextJobMap = new Map<number, {status: string; stage: string}>();
      for (const j of (jobsJson as {items?: Array<{status?: string; stage?: string; video_file_id?: number | null}>}).items || []) {
        if (j.status !== 'running' && j.status !== 'queued') continue;
        const vid = j.video_file_id == null ? NaN : Number(j.video_file_id);
        if (!Number.isInteger(vid) || vid <= 0) continue;
        const prev = nextJobMap.get(vid);
        if (!prev || j.status === 'running') {
          nextJobMap.set(vid, {status: j.status, stage: (j.stage || 'remuxing').toLowerCase()});
        }
      }
      setActiveJobMap(nextJobMap);
      const nextVideos =
        filter === 'REMUX_AUDIO_ONLY'
          ? libRes.items.filter((v) => !nextJobMap.has(v.id))
          : libRes.items;
      setVideos(nextVideos);
      if (filter === 'REMUX_AUDIO_ONLY' && !searchQuery.trim()) {
        setActiveRemuxCount(libRes.items.length - nextVideos.length);
      } else if (nextJobMap.size === 0) {
        setActiveRemuxCount(0);
      } else if (filter === 'ALL' && !searchQuery.trim()) {
        setActiveRemuxCount(
          libRes.items.filter((v) => v.roku_status === 'REMUX_AUDIO_ONLY' && nextJobMap.has(v.id)).length,
        );
      }
      setSelectedIds((prev) => {
        if (prev.size === 0) return prev;
        let changed = false;
        const next = new Set<number>();
        for (const id of prev) {
          if (!nextJobMap.has(id)) next.add(id);
          else changed = true;
        }
        return changed ? next : prev;
      });
      setCounts({
        by_status: libRes.counts.by_status,
        foreign_total: libRes.counts.foreign_total,
      });
      setEvents(evRes.items);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Unable to load video catalog', 'danger');
    } finally {
      setLoading(false);
    }
  }, [filter, searchQuery, onNotify]);

  useEffect(() => {
    void loadData();
  }, [loadData, refreshToken]);

  useEffect(() => {
    setSelectedIds(new Set());
  }, [filter]);

  useEffect(() => {
    const onChanged = () => void loadData();
    window.addEventListener('mm:video-jobs-changed', onChanged);
    return () => window.removeEventListener('mm:video-jobs-changed', onChanged);
  }, [loadData]);

  const handleScan = async () => {
    setScanning(true);
    try {
      const res = await scanVideoLibraries('all', false);
      onNotify(`Scanned ${res.total_scanned} video files (${res.foreign_count} foreign protected)`, 'success');
      await loadData();
      onRefreshSystemInfo();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Video scan failed', 'danger');
    } finally {
      setScanning(false);
    }
  };

  const handleSyncArr = async () => {
    setSyncingArr(true);
    try {
      const res = await syncArrLibraries();
      const total =
        res.radarr.synced_movies + res.sonarr.synced_episodes + res.sonarr.synced_series;
      onNotify(`Arr sync complete (${total} records linked)`, 'success');
      await loadData();
      onRefreshSystemInfo();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Arr sync failed', 'danger');
    } finally {
      setSyncingArr(false);
    }
  };

  const handleQueueSelected = async () => {
    const ids = Array.from(selectedIds);
    if (ids.length === 0) return;
    setQueueingBatch(true);
    try {
      const res = await enqueueVideoJobs({video_file_ids: ids});
      onNotify(`Queued ${res.enqueued} video remux job(s)`, 'success');
      setSelectedIds(new Set());
      await loadData();
      onJobsChanged();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed to queue selected videos', 'danger');
    } finally {
      setQueueingBatch(false);
    }
  };

  const handleCopyWebhook = async (key: string, url: string) => {
    try {
      await navigator.clipboard.writeText(url);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey(null), 1600);
    } catch {
      onNotify('Copy failed; select URL manually', 'info');
    }
  };

  const handleToggleAutoRemux = async (next: boolean) => {
    try {
      const updated = await patchRuntimeSettings({arr_auto_remux_on_import: next});
      onRuntimeSettingsUpdated(updated);
      onNotify(
        next ? 'Auto-Remux Audio on Import enabled' : 'Auto-Remux Audio on Import paused',
        'info',
      );
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed to update setting', 'danger');
    }
  };

  const [lastSelectedId, setLastSelectedId] = useState<number | null>(null);

  const selectableVideos = useMemo(
    () => videos.filter((v) => v.roku_status === 'REMUX_AUDIO_ONLY' && !activeJobMap.has(v.id)),
    [videos, activeJobMap],
  );

  const allSelectableSelected =
    selectableVideos.length > 0 && selectableVideos.every((v) => selectedIds.has(v.id));

  const toggleSelectAll = () => {
    if (allSelectableSelected) {
      setSelectedIds(new Set());
    } else {
      setSelectedIds(new Set(selectableVideos.map((v) => v.id)));
    }
  };

  const toggleSelect = (id: number, shiftKey = false) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (shiftKey && lastSelectedId !== null) {
        const ids = selectableVideos.map((v) => v.id);
        const a = ids.indexOf(lastSelectedId);
        const b = ids.indexOf(id);
        if (a !== -1 && b !== -1) {
          const [lo, hi] = a < b ? [a, b] : [b, a];
          const shouldSelect = !prev.has(id);
          for (let i = lo; i <= hi; i++) {
            if (shouldSelect) next.add(ids[i]);
            else next.delete(ids[i]);
          }
          return next;
        }
      }
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
    setLastSelectedId(id);
  };

  const totalVideos = useMemo(
    () =>
      Object.values(counts.by_status).reduce((acc, n) => acc + n, 0),
    [counts.by_status],
  );

  const filterOptions: Array<{id: VideoFilterId; label: string; count?: number}> = [
    {id: 'ALL', label: 'All', count: totalVideos},
    {id: 'REMUX_AUDIO_ONLY', label: 'Needs Remux', count: Math.max(0, (counts.by_status.REMUX_AUDIO_ONLY || 0) - activeRemuxCount)},
    {id: 'FOREIGN', label: 'Foreign Protected', count: counts.foreign_total || 0},
    {id: 'REVIEW_REQUIRED', label: 'Review Required', count: counts.by_status.REVIEW_REQUIRED || 0},
    {
      id: 'VIDEO_TRANSCODE_NEEDED',
      label: 'Video Transcode',
      count: counts.by_status.VIDEO_TRANSCODE_NEEDED || 0,
    },
    {
      id: 'DIRECT_PLAY_READY',
      label: 'Direct Play Ready',
      count: counts.by_status.DIRECT_PLAY_READY || 0,
    },
  ];

  const radarrWebhook = 'http://music-curator:3090/api/webhooks/radarr';
  const sonarrWebhook = 'http://music-curator:3090/api/webhooks/sonarr';

  return (
    <section aria-label="Movies and TV workspace" className="space-y-5">
      {/* Header & CommandBar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[22px] font-semibold tracking-tight text-foreground">
            Movies &amp; TV
          </h1>
          <p className="text-[13px] text-muted-foreground mt-0.5">
            Roku Direct Play inspector, Foreign-Film shield, interactive stream planner, and Radarr/Sonarr feed.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={scanning}
            onClick={() => void handleScan()}
            className="fluent-btn-secondary h-[34px] px-3 text-[12px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap cursor-pointer disabled:opacity-50"
          >
            <ScanSearch className={cn('h-3.5 w-3.5', scanning && 'animate-spin')} aria-hidden="true" />
            <span>{scanning ? 'Scanning…' : 'Scan Movies & TV'}</span>
          </button>

          <button
            type="button"
            disabled={syncingArr}
            onClick={() => void handleSyncArr()}
            className="fluent-btn-secondary h-[34px] px-3 text-[12px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap cursor-pointer disabled:opacity-50"
          >
            <RefreshCw className={cn('h-3.5 w-3.5', syncingArr && 'animate-spin')} aria-hidden="true" />
            <span>{syncingArr ? 'Syncing…' : 'Sync Arr'}</span>
          </button>

          {selectableVideos.length > 0 && (
            <button
              type="button"
              onClick={toggleSelectAll}
              className="fluent-btn-secondary h-[34px] px-3 text-[12px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap cursor-pointer"
            >
              <span>
                {allSelectableSelected ? 'Clear Selection' : `Select All (${selectableVideos.length})`}
              </span>
            </button>
          )}

          <button
            type="button"
            disabled={selectedIds.size === 0 || queueingBatch}
            onClick={() => void handleQueueSelected()}
            className="fluent-btn-primary h-[34px] px-3.5 text-[12px] inline-flex items-center gap-1.5 whitespace-nowrap cursor-pointer disabled:opacity-45"
          >
            <Play className="h-3.5 w-3.5" aria-hidden="true" />
            <span>
              {queueingBatch ? 'Queueing…' : `Queue Selected (${selectedIds.size})`}
            </span>
          </button>
        </div>
      </div>

      {/* Compact Dropzone */}
      <MediaDropzone
        variant="compact"
        uploading={uploading}
        progress={uploadProgress}
        onFilesSelected={onFilesSelected}
      />

      {/* Segmented Status Filters */}
      <div className="overflow-x-auto pb-1">
        <FluentSegmentedControl
          options={filterOptions}
          value={filter}
          onChange={setFilter}
          ariaLabel="Filter videos by Roku compatibility"
        />
      </div>

      {/* Video Inspector Table */}
      <div className="fluent-card overflow-hidden">
        {loading ? (
          <div className="p-6 text-[13px] text-muted-foreground">Loading video inspector…</div>
        ) : videos.length === 0 ? (
          <div className="px-6 py-10 text-center space-y-3">
            <Film className="h-8 w-8 text-muted-foreground mx-auto" aria-hidden="true" />
            <div className="space-y-1">
              <p className="text-[14px] font-medium text-foreground">
                No inspected videos match this filter
              </p>
              <p className="text-[12px] text-muted-foreground">
                Drop an MKV/MP4 file above or run a Movies &amp; TV library scan.
              </p>
            </div>
            <button
              type="button"
              onClick={() => void handleScan()}
              className="fluent-btn-primary h-[34px] px-4 text-[12px] cursor-pointer"
            >
              Scan Movies &amp; TV
            </button>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-[13px]">
              <thead>
                <tr className="border-b border-border text-[12px] text-muted-foreground">
                  <th className="py-2.5 pl-4 pr-2 w-10">
                    <button
                      type="button"
                      role="checkbox"
                      aria-checked={allSelectableSelected}
                      aria-label={allSelectableSelected ? 'Deselect all remuxable videos' : 'Select all remuxable videos'}
                      disabled={selectableVideos.length === 0}
                      onClick={toggleSelectAll}
                      className={cn(
                        'h-5 w-5 rounded-[5px] border inline-flex items-center justify-center transition-colors cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed',
                        allSelectableSelected
                          ? 'bg-[var(--fluent-accent)] border-[var(--fluent-accent)] text-white'
                          : 'border-border bg-transparent hover:border-foreground/40',
                      )}
                    >
                      {allSelectableSelected && (
                        <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true">
                          <path d="M3.5 8.5L6.5 11.5L12.5 4.5" strokeLinecap="round" strokeLinejoin="round" />
                        </svg>
                      )}
                    </button>
                  </th>
                  <th className="py-2.5 px-3 font-medium">Title · Size · Resolution</th>
                  <th className="py-2.5 px-3 font-medium">Roku Status</th>
                  <th className="py-2.5 px-3 font-medium">Origin / Shield</th>
                  <th className="py-2.5 px-3 font-medium">Audio Plan</th>
                  <th className="py-2.5 pl-3 pr-4 text-right font-medium">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {videos.map((video) => {
                  const selected = selectedIds.has(video.id);
                  const activeJob = activeJobMap.get(video.id);
                  const st = activeJob
                    ? activeJob.status === 'running'
                      ? {label: activeJob.stage === 'swapping' ? 'Swapping' : 'Remuxing', tone: 'neutral' as const}
                      : {label: 'Queued', tone: 'warning' as const}
                    : rokuStatusMeta(video.roku_status);
                  const audio = getAudioSummary(video);
                  const selectable = video.roku_status === 'REMUX_AUDIO_ONLY' && !activeJob;
                  return (
                    <tr key={video.id} className="hover:bg-[var(--fluent-layer-1-hover)]">
                      <td className="py-3 pl-4 pr-2 align-middle">
                        <button
                          type="button"
                          role="checkbox"
                          aria-checked={selected}
                          aria-label={`Select ${video.title}`}
                          disabled={!selectable}
                          onClick={(e) => toggleSelect(video.id, e.shiftKey)}
                          className={cn(
                            'h-5 w-5 rounded-[5px] border inline-flex items-center justify-center transition-colors cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed',
                            selected
                              ? 'bg-[var(--fluent-accent)] border-[var(--fluent-accent)] text-[var(--fluent-accent-fg)]'
                              : 'border-border-strong bg-transparent',
                          )}
                        >
                          {selected && <Check className="h-3.5 w-3.5" aria-hidden="true" />}
                        </button>
                      </td>

                      <td className="py-3 px-3 min-w-[220px]">
                        <div className="font-medium text-foreground">
                          {video.title}
                          {video.year ? (
                            <span className="text-muted-foreground font-normal ml-1.5 fluent-tabular">
                              ({video.year})
                            </span>
                          ) : null}
                        </div>
                        <div className="text-[11px] text-muted-foreground fluent-tabular mt-0.5">
                          {formatBytes(video.size_bytes)} · {getResolutionHdr(video)}
                          {video.source === 'intake' ? ' · Intake' : ''}
                        </div>
                      </td>

                      <td className="py-3 px-3 whitespace-nowrap">
                        <FluentStatusBadge tone={st.tone}>{st.label}</FluentStatusBadge>
                      </td>

                      <td className="py-3 px-3 whitespace-nowrap">
                        {video.is_foreign_film ? (
                          <FluentStatusBadge tone="info">
                            <Shield className="h-3 w-3" aria-hidden="true" />
                            <span>
                              {video.origin_lang_name} ({video.origin_source})
                            </span>
                          </FluentStatusBadge>
                        ) : (
                          <span className="text-[12px] text-muted-foreground">
                            {video.origin_lang_name} · {video.origin_source}
                          </span>
                        )}
                      </td>

                      <td className="py-3 px-3 text-[12px] whitespace-nowrap">
                        <span className="text-muted-foreground">{audio.before}</span>
                        <span className="mx-1.5 text-muted-foreground" aria-hidden="true">
                          -&gt;
                        </span>
                        <span className="text-foreground font-medium">{audio.after}</span>
                      </td>

                      <td className="py-3 pl-3 pr-4 text-right whitespace-nowrap">
                        <button
                          type="button"
                          onClick={() => onOpenPlanner(video)}
                          className="fluent-btn-secondary h-[30px] px-3 text-[12px] font-medium inline-flex items-center gap-1.5 cursor-pointer"
                        >
                          <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Plan / Remux</span>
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

      {/* Collapsible Radarr & Sonarr Integration Expander */}
      <FluentExpander
        title="Radarr & Sonarr Webhooks and Imports"
        subtitle="Webhook endpoints, connection tests, auto-remux policy, and recent import events"
        icon={Webhook}
        badge={
          <FluentStatusBadge
            tone={
              systemInfo?.integrations.radarr.status === 'connected' ||
              systemInfo?.integrations.sonarr.status === 'connected'
                ? 'success'
                : 'neutral'
            }
          >
            {events.length} recent
          </FluentStatusBadge>
        }
      >
        <div className="space-y-4">
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
            {[
              {key: 'radarr', label: 'Radarr Webhook URL', url: radarrWebhook},
              {key: 'sonarr', label: 'Sonarr Webhook URL', url: sonarrWebhook},
            ].map((hook) => (
              <div key={hook.key} className="fluent-card p-3 space-y-1.5">
                <div className="text-[12px] font-medium text-foreground">{hook.label}</div>
                <div className="flex items-center gap-2">
                  <code className="fluent-input flex-1 px-2.5 py-1.5 text-[11px] font-mono truncate">
                    {hook.url}
                  </code>
                  <button
                    type="button"
                    onClick={() => void handleCopyWebhook(hook.key, hook.url)}
                    className="fluent-btn-secondary h-[30px] px-2.5 text-[11px] inline-flex items-center gap-1 cursor-pointer shrink-0"
                  >
                    {copiedKey === hook.key ? (
                      <Check className="h-3.5 w-3.5 text-[var(--fluent-success)]" aria-hidden="true" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                    )}
                    <span>{copiedKey === hook.key ? 'Copied' : 'Copy'}</span>
                  </button>
                </div>
              </div>
            ))}
          </div>

          <div className="fluent-card p-3.5 flex flex-wrap items-center justify-between gap-4">
            <FluentToggleSwitch
              checked={Boolean(runtimeSettings?.arr_auto_remux_on_import)}
              onChange={(next) => void handleToggleAutoRemux(next)}
              label="Auto-Remux Audio on Import"
              description="Automatically queue Roku audio remux when Radarr/Sonarr imports a new file."
              className="flex-1 min-w-[260px]"
            />
            <button
              type="button"
              onClick={onRefreshSystemInfo}
              className="fluent-btn-secondary h-[32px] px-3 text-[12px] font-medium whitespace-nowrap cursor-pointer"
            >
              Test Arr Connections
            </button>
          </div>

          {events.length > 0 && (
            <div className="space-y-1.5">
              <div className="text-[12px] font-semibold text-foreground">Recent Imports</div>
              <div className="divide-y divide-border fluent-card overflow-hidden text-[12px]">
                {events.slice(0, 8).map((ev) => (
                  <div
                    key={ev.id}
                    className="px-3 py-2 flex flex-wrap items-center justify-between gap-2"
                  >
                    <div className="min-w-0">
                      <span className="font-medium text-foreground">
                        {ev.title || ev.file_path || ev.event_type}
                      </span>
                      <span className="text-muted-foreground ml-2 uppercase text-[11px]">
                        {ev.source} · {ev.event_type}
                      </span>
                    </div>
                    <FluentStatusBadge tone={ev.status === 'processed' ? 'success' : 'neutral'}>
                      {ev.action_taken || ev.status}
                    </FluentStatusBadge>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </FluentExpander>
    </section>
  );
}
