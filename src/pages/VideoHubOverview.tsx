import {RefreshCw} from 'lucide-react';
import type {IntegrationStatusInfo, RootSpaceInfo, SystemInfoResponse} from '../lib/api';
import {cn} from '../lib/utils';

interface VideoHubOverviewProps {
  systemInfo: SystemInfoResponse | null;
  loading: boolean;
  refreshing: boolean;
  onRefresh: () => void;
}

function formatGb(val: number | null | undefined): string {
  if (val === null || val === undefined) return 'Not mounted';
  return `${val.toLocaleString(undefined, {minimumFractionDigits: 1, maximumFractionDigits: 1})} GB`;
}

function statusMeta(status: IntegrationStatusInfo['status'] | undefined): {
  label: string;
  toneClass: string;
} {
  if (status === 'connected') {
    return {label: 'Connected', toneClass: 'text-success'};
  }
  if (status === 'unreachable') {
    return {label: 'Unreachable', toneClass: 'text-danger'};
  }
  return {label: 'Unconfigured', toneClass: 'text-muted-foreground'};
}

function MountRow({
  label,
  purpose,
  info,
}: {
  label: string;
  purpose: string;
  info: RootSpaceInfo | undefined;
}) {
  return (
    <tr className="align-top">
      <td className="py-3 pl-4 pr-3 font-medium text-foreground whitespace-nowrap">
        {label}
      </td>
      <td className="py-3 px-3 font-mono text-[12px] text-foreground-secondary break-all">
        {info?.path ?? '—'}
      </td>
      <td className="py-3 px-3 text-[12px] text-muted-foreground">{purpose}</td>
      <td className="py-3 px-3 text-right font-mono text-[12px] tabular-nums text-foreground whitespace-nowrap">
        {formatGb(info?.free_space_gb)}
      </td>
      <td className="py-3 pl-3 pr-4 text-right text-[12px] whitespace-nowrap">
        {info?.exists ? (
          <span className={info.writable ? 'text-success font-medium' : 'text-warning font-medium'}>
            {info.writable ? 'Read-Write' : 'Read-Only'}
          </span>
        ) : (
          <span className="text-muted-foreground">Absent</span>
        )}
      </td>
    </tr>
  );
}

export function VideoHubOverview({
  systemInfo,
  loading,
  refreshing,
  onRefresh,
}: VideoHubOverviewProps) {
  const moviesRoot = systemInfo?.roots.movies;
  const tvRoot = systemInfo?.roots.tv;
  const stagingRoot = systemInfo?.roots.staging;
  const ffmpeg = systemInfo?.binaries.ffmpeg;
  const ffprobe = systemInfo?.binaries.ffprobe;
  const defaults = systemInfo?.defaults;

  const integrations: Array<{
    name: string;
    role: string;
    data: IntegrationStatusInfo | undefined;
  }> = [
    {
      name: 'Radarr',
      role: 'Authoritative movie origin language, TMDB IDs & import webhooks',
      data: systemInfo?.integrations.radarr,
    },
    {
      name: 'Sonarr',
      role: 'Authoritative series origin language, TVDB IDs & episode webhooks',
      data: systemInfo?.integrations.sonarr,
    },
    {
      name: 'Jellyfin',
      role: 'Post-swap library refresh & fallback NFO/API metadata lookup',
      data: systemInfo?.integrations.jellyfin,
    },
  ];

  return (
    <section aria-label="Movies and TV runtime workspace" className="space-y-8">
      {/* Header */}
      <div className="flex flex-wrap items-end justify-between gap-4 border-b border-border pb-5">
        <div className="space-y-1.5">
          <h1 className="text-[22px] font-semibold tracking-tight text-foreground">
            Movies &amp; TV
          </h1>
          <p className="text-[14px] text-muted-foreground max-w-[70ch]">
            Dedicated video runtime for Roku Direct Play compatibility, lossless audio remuxing,
            Foreign Film Protection, and live Radarr + Sonarr intake — separated cleanly from Music workflows.
          </p>
        </div>

        <button
          type="button"
          onClick={onRefresh}
          disabled={loading || refreshing}
          className="inline-flex items-center gap-2 border border-border bg-background px-3.5 py-2 text-[12px] font-medium text-foreground hover:border-border-strong transition-colors whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-50"
        >
          <RefreshCw
            className={cn('h-3.5 w-3.5', (loading || refreshing) && 'animate-spin')}
            aria-hidden="true"
          />
          <span>{refreshing ? 'Checking Runtime…' : 'Refresh Runtime'}</span>
        </button>
      </div>

      {/* Video & Staging Headroom Strip */}
      <div className="archival-card grid grid-cols-2 bg-surface sm:grid-cols-4 divide-y sm:divide-y-0 sm:divide-x divide-border-side">
        <div className="px-4 py-3.5 space-y-1">
          <p className="text-[12px] text-muted-foreground">Movies Free (D:)</p>
          <p className="font-mono text-[20px] font-medium tabular-nums text-foreground">
            {loading ? '—' : formatGb(moviesRoot?.free_space_gb)}
          </p>
          <p className="text-[11px] text-muted-foreground font-mono">
            {moviesRoot?.path ?? '/media/movies'}
          </p>
        </div>
        <div className="px-4 py-3.5 space-y-1">
          <p className="text-[12px] text-muted-foreground">TV Free (D:)</p>
          <p className="font-mono text-[20px] font-medium tabular-nums text-foreground">
            {loading ? '—' : formatGb(tvRoot?.free_space_gb)}
          </p>
          <p className="text-[11px] text-muted-foreground font-mono">
            {tvRoot?.path ?? '/media/tv'}
          </p>
        </div>
        <div className="px-4 py-3.5 space-y-1">
          <p className="text-[12px] text-muted-foreground">Staging Headroom (C:)</p>
          <p className="font-mono text-[20px] font-medium tabular-nums text-foreground">
            {loading ? '—' : formatGb(stagingRoot?.free_space_gb)}
          </p>
          <p className="text-[11px] text-muted-foreground font-mono tabular-nums">
            Threshold {defaults?.min_free_space_multiplier ?? 1.15}× source size
          </p>
        </div>
        <div className="px-4 py-3.5 space-y-1">
          <p className="text-[12px] text-muted-foreground">FFmpeg / FFprobe</p>
          <p className="font-mono text-[20px] font-medium tabular-nums text-foreground">
            {loading
              ? '—'
              : ffmpeg?.available && ffprobe?.available
                ? 'Ready'
                : 'Container Only'}
          </p>
          <p className="text-[11px] text-muted-foreground">
            {ffmpeg?.available ? 'Bundled on PATH' : 'Bundled in Docker runtime'}
          </p>
        </div>
      </div>

      {/* Video Storage Mounts Table */}
      <div className="space-y-3">
        <div className="flex items-baseline justify-between gap-4">
          <h2 className="text-[15px] font-medium text-foreground">
            Video &amp; Staging Mounts
          </h2>
          <span className="text-[12px] text-muted-foreground">
            Auto-routes remux temp &amp; .orig backups to /staging when media drive headroom &lt; 1.15×
          </span>
        </div>

        <div className="border border-border-side bg-background overflow-x-auto">
          <table className="w-full border-collapse text-left text-[13px]">
            <thead>
              <tr className="border-b border-border bg-surface text-[12px] text-muted-foreground">
                <th className="py-2.5 pl-4 pr-3 font-medium">Mount</th>
                <th className="py-2.5 px-3 font-medium">Container Path</th>
                <th className="py-2.5 px-3 font-medium">Purpose</th>
                <th className="py-2.5 px-3 text-right font-medium">Free Space</th>
                <th className="py-2.5 pl-3 pr-4 text-right font-medium">Access</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              <MountRow
                label="Movies Library"
                purpose="Jellyfin + Radarr + Roku Direct Play"
                info={moviesRoot}
              />
              <MountRow
                label="TV Library"
                purpose="Jellyfin + Sonarr + Roku Direct Play"
                info={tvRoot}
              />
              <MountRow
                label="Staging Drive"
                purpose="Temp remux workspace & .orig rollback backups"
                info={stagingRoot}
              />
            </tbody>
          </table>
        </div>
      </div>

      {/* Radarr, Sonarr & Jellyfin Local Integrations */}
      <div className="space-y-3">
        <div className="flex items-baseline justify-between gap-4">
          <h2 className="text-[15px] font-medium text-foreground">
            Local Media Server Integrations
          </h2>
          <span className="text-[12px] text-muted-foreground font-mono tabular-nums">
            Auto-remux on import: {defaults?.arr_auto_remux_on_import ? 'Enabled' : 'Off (inspect & plan only)'}
          </span>
        </div>

        <div className="border border-border-side bg-background overflow-x-auto">
          <table className="w-full border-collapse text-left text-[13px]">
            <thead>
              <tr className="border-b border-border bg-surface text-[12px] text-muted-foreground">
                <th className="py-2.5 pl-4 pr-3 font-medium">Service</th>
                <th className="py-2.5 px-3 font-medium">Host</th>
                <th className="py-2.5 px-3 font-medium">Role in Video Pipeline</th>
                <th className="py-2.5 px-3 font-medium">Detail</th>
                <th className="py-2.5 pl-3 pr-4 text-right font-medium">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {integrations.map((item) => {
                const st = statusMeta(item.data?.status);
                return (
                  <tr key={item.name} className="align-top">
                    <td className="py-3 pl-4 pr-3 font-medium text-foreground whitespace-nowrap">
                      {item.name}
                    </td>
                    <td className="py-3 px-3 font-mono text-[12px] text-foreground-secondary whitespace-nowrap">
                      {item.data?.url_host ?? '—'}
                    </td>
                    <td className="py-3 px-3 text-[12px] text-muted-foreground">
                      {item.role}
                    </td>
                    <td className="py-3 px-3 text-[12px] text-muted-foreground">
                      {item.data?.detail ?? '—'}
                    </td>
                    <td className="py-3 pl-3 pr-4 text-right whitespace-nowrap">
                      <span className={cn('text-[12px] font-medium', st.toneClass)}>
                        {st.label}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* Video Pipeline Readiness */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <div className="archival-card bg-surface p-5 space-y-2">
          <div className="flex items-baseline justify-between gap-2">
            <h3 className="text-[14px] font-medium text-foreground">
              Roku Compatibility Inspector &amp; Foreign Film Shield
            </h3>
            <span className="font-mono text-[12px] text-muted-foreground">Pass 4</span>
          </div>
          <p className="text-[13px] text-muted-foreground leading-relaxed">
            SQLite tables (<code className="font-mono text-[12px]">video_files</code>,{' '}
            <code className="font-mono text-[12px]">video_streams</code>,{' '}
            <code className="font-mono text-[12px]">arr_webhook_events</code>) are provisioned and ready
            for ffprobe codec inspection, Radarr/Sonarr original-language sync, and automatic foreign-audio protection.
          </p>
        </div>

        <div className="archival-card bg-surface p-5 space-y-2">
          <div className="flex items-baseline justify-between gap-2">
            <h3 className="text-[14px] font-medium text-foreground">
              Lossless Remux Worker &amp; Staging Swap
            </h3>
            <span className="font-mono text-[12px] text-muted-foreground">Pass 5</span>
          </div>
          <p className="text-[13px] text-muted-foreground leading-relaxed">
            Queue ledger (<code className="font-mono text-[12px]">video_jobs</code>) and{' '}
            <code className="font-mono text-[12px]">/staging</code> preflight monitoring are online for
            lossless <code className="font-mono text-[12px]">-c:v copy</code> remuxes delivering AC3/EAC3 5.1 + AAC 2.0 stereo with 1-click rollback.
          </p>
        </div>
      </div>
    </section>
  );
}
