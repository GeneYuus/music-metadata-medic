import {
  ArrowRight,
  Download,
  FileAudio2,
  FileVideo2,
  FolderSearch,
  HardDrive,
  Server,
} from 'lucide-react';
import {useState, type FormEvent} from 'react';
import {
  getIntakeDownloadUrl,
  type IntakeItemRecord,
  type SyncStatusResponse,
  type SystemInfoResponse,
} from '../lib/api';
import {FluentStatusBadge} from '../components/FluentControls';
import {MediaDropzone, type ActiveUploadProgress} from '../components/MediaDropzone';
import type {HubSection} from '../components/FluentNavShell';

export interface IntakeHubProps {
  systemInfo: SystemInfoResponse | null;
  syncStatus: SyncStatusResponse | null;
  intakeItems: IntakeItemRecord[];
  uploading: boolean;
  uploadProgress: ActiveUploadProgress | null;
  inspectingPath: boolean;
  busyActions: {
    videoScan?: boolean;
    musicScan?: boolean;
    arrSync?: boolean;
    musicAudit?: boolean;
  };
  videoNeedsRemuxCount: number;
  musicFindingsCount: number;
  activeJobsCount: number;
  onFilesSelected: (files: File[]) => void;
  onInspectPath: (serverPath: string) => Promise<void>;
  onOpenIntakeItem: (item: IntakeItemRecord) => void;
  onScanVideos: () => void;
  onScanMusic: () => void;
  onSyncArr: () => void;
  onRunMusicAudit: () => void;
  onNavigate: (section: HubSection) => void;
}

function formatGb(val: number | null | undefined): string {
  if (val === null || val === undefined) return 'Not mounted';
  return `${val.toLocaleString(undefined, {minimumFractionDigits: 1, maximumFractionDigits: 1})} GB`;
}

function formatBytes(bytes: number): string {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export function IntakeHub({
  systemInfo,
  syncStatus,
  intakeItems,
  uploading,
  uploadProgress,
  inspectingPath,
  busyActions,
  videoNeedsRemuxCount,
  musicFindingsCount,
  activeJobsCount,
  onFilesSelected,
  onInspectPath,
  onOpenIntakeItem,
  onScanVideos,
  onScanMusic,
  onSyncArr,
  onRunMusicAudit,
  onNavigate,
}: IntakeHubProps) {
  const [serverPath, setServerPath] = useState('');

  const handlePathSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (!serverPath.trim()) return;
    void onInspectPath(serverPath.trim());
  };

  const dFree =
    systemInfo?.roots.movies.free_space_gb ??
    systemInfo?.roots.music.free_space_gb ??
    systemInfo?.roots.tv.free_space_gb;
  const cFree = systemInfo?.roots.staging.free_space_gb;
  const jf = systemInfo?.integrations.jellyfin;
  const radarr = systemInfo?.integrations.radarr;
  const sonarr = systemInfo?.integrations.sonarr;

  return (
    <section aria-label="Intake and Hub" className="space-y-6">
      {/* Page Title */}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[22px] font-semibold tracking-tight text-foreground">
            Intake &amp; Hub
          </h1>
          <p className="text-[13px] text-muted-foreground mt-0.5">
            Drop media for instant Roku or tag inspection, or launch library scans across Music and Video.
          </p>
        </div>
      </div>

      {/* Primary Interactive Media Dropzone & 1-Click Library Actions */}
      <MediaDropzone
        variant="full"
        uploading={uploading}
        progress={uploadProgress}
        onFilesSelected={onFilesSelected}
        onScanVideos={onScanVideos}
        onScanMusic={onScanMusic}
        onSyncArr={onSyncArr}
        onRunMusicAudit={onRunMusicAudit}
        busyActions={busyActions}
      />

      {/* Quick Server Path Inspector */}
      <form
        onSubmit={handlePathSubmit}
        className="fluent-card p-4 flex flex-col sm:flex-row sm:items-center gap-3"
      >
        <div className="flex items-center gap-2.5 shrink-0">
          <FolderSearch className="h-4 w-4 text-[var(--fluent-accent)]" aria-hidden="true" />
          <span className="text-[13px] font-medium text-foreground">Inspect Server Path</span>
        </div>
        <input
          type="text"
          value={serverPath}
          onChange={(e) => setServerPath(e.target.value)}
          placeholder="/media/movies/Film (2024)/Film.mkv or /media/music/Artist/Album/01.flac"
          className="fluent-input flex-1 h-[34px] px-3 text-[13px] font-mono"
        />
        <button
          type="submit"
          disabled={inspectingPath || !serverPath.trim()}
          className="fluent-btn-secondary h-[34px] px-4 text-[12px] font-medium whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-50"
        >
          {inspectingPath ? 'Inspecting…' : 'Inspect File'}
        </button>
      </form>

      {/* Drive Headroom & Workspace Readiness Strip */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        <div className="fluent-card p-4 space-y-1.5">
          <div className="flex items-center justify-between text-[12px] text-muted-foreground">
            <span>D:\Jellymedia Headroom</span>
            <HardDrive className="h-3.5 w-3.5" aria-hidden="true" />
          </div>
          <p className="fluent-tabular text-[20px] font-semibold text-foreground">
            {formatGb(dFree)}
          </p>
          <p className="text-[11px] text-muted-foreground font-mono truncate">
            /media/movies · /tv · /music
          </p>
        </div>

        <div className="fluent-card p-4 space-y-1.5">
          <div className="flex items-center justify-between text-[12px] text-muted-foreground">
            <span>C:\Temp (/staging)</span>
            <HardDrive className="h-3.5 w-3.5" aria-hidden="true" />
          </div>
          <p className="fluent-tabular text-[20px] font-semibold text-foreground">
            {formatGb(cFree)}
          </p>
          <p className="text-[11px] text-muted-foreground">
            Remux temp &amp; .orig rollback backups
          </p>
        </div>

        <button
          type="button"
          onClick={() => onNavigate('video')}
          className="fluent-card p-4 space-y-1.5 text-left hover:bg-[var(--fluent-layer-1-hover)] transition-colors cursor-pointer"
        >
          <div className="flex items-center justify-between text-[12px] text-muted-foreground">
            <span>Movies &amp; TV Queue</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </div>
          <p className="fluent-tabular text-[20px] font-semibold text-foreground">
            {videoNeedsRemuxCount}
          </p>
          <p className="text-[11px] text-muted-foreground">
            Titles needing remux or review
          </p>
        </button>

        <button
          type="button"
          onClick={() => onNavigate(activeJobsCount > 0 ? 'jobs' : 'music')}
          className="fluent-card p-4 space-y-1.5 text-left hover:bg-[var(--fluent-layer-1-hover)] transition-colors cursor-pointer"
        >
          <div className="flex items-center justify-between text-[12px] text-muted-foreground">
            <span>{activeJobsCount > 0 ? 'Active FFmpeg Jobs' : 'Music Anomalies'}</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </div>
          <p className="fluent-tabular text-[20px] font-semibold text-foreground">
            {activeJobsCount > 0 ? activeJobsCount : musicFindingsCount}
          </p>
          <p className="text-[11px] text-muted-foreground">
            {activeJobsCount > 0 ? 'View live progress & backups' : 'Open Music anomaly auditor'}
          </p>
        </button>
      </div>

      {/* System Health Summary */}
      <div className="fluent-card p-4">
        <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-border">
          <div className="flex items-center gap-2">
            <Server className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
            <h2 className="text-[14px] font-semibold text-foreground">
              Connected Services &amp; Tools
            </h2>
          </div>
          <button
            type="button"
            onClick={() => onNavigate('settings')}
            className="text-[12px] text-[var(--fluent-accent)] hover:underline cursor-pointer"
          >
            Configure integrations
          </button>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 pt-3 text-[12px]">
          <div className="flex items-center justify-between gap-2">
            <span className="text-muted-foreground">Jellyfin</span>
            <FluentStatusBadge
              tone={
                jf?.status === 'connected'
                  ? 'success'
                  : jf?.status === 'unreachable'
                    ? 'danger'
                    : 'neutral'
              }
            >
              {jf?.status === 'connected'
                ? 'Connected'
                : jf?.status === 'unreachable'
                  ? 'Unreachable'
                  : 'Unconfigured'}
            </FluentStatusBadge>
          </div>
          <div className="flex items-center justify-between gap-2">
            <span className="text-muted-foreground">Radarr</span>
            <FluentStatusBadge
              tone={
                radarr?.status === 'connected'
                  ? 'success'
                  : radarr?.status === 'unreachable'
                    ? 'danger'
                    : 'neutral'
              }
            >
              {radarr?.status === 'connected'
                ? 'Connected'
                : radarr?.status === 'unreachable'
                  ? 'Unreachable'
                  : 'Unconfigured'}
            </FluentStatusBadge>
          </div>
          <div className="flex items-center justify-between gap-2">
            <span className="text-muted-foreground">Sonarr</span>
            <FluentStatusBadge
              tone={
                sonarr?.status === 'connected'
                  ? 'success'
                  : sonarr?.status === 'unreachable'
                    ? 'danger'
                    : 'neutral'
              }
            >
              {sonarr?.status === 'connected'
                ? 'Connected'
                : sonarr?.status === 'unreachable'
                  ? 'Unreachable'
                  : 'Unconfigured'}
            </FluentStatusBadge>
          </div>
          <div className="flex items-center justify-between gap-2">
            <span className="text-muted-foreground">Control4 SMB</span>
            <FluentStatusBadge tone={syncStatus?.control4_dirty ? 'warning' : 'success'}>
              {syncStatus?.control4_dirty
                ? `${syncStatus.control4_dirty_count || 1} pending`
                : 'Synced'}
            </FluentStatusBadge>
          </div>
        </div>
      </div>

      {/* Recent Intake Items */}
      <div className="fluent-card overflow-hidden">
        <div className="px-4 py-3 border-b border-border flex items-center justify-between gap-3">
          <h2 className="text-[14px] font-semibold text-foreground">Recent Media Intake</h2>
          <span className="fluent-tabular text-[12px] text-muted-foreground">
            {intakeItems.length} item{intakeItems.length === 1 ? '' : 's'}
          </span>
        </div>

        {intakeItems.length === 0 ? (
          <div className="px-4 py-8 text-center text-[13px] text-muted-foreground">
            No files staged yet. Drag a video or audio file onto the dropzone above to inspect it.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-[13px]">
              <thead>
                <tr className="border-b border-border text-[12px] text-muted-foreground">
                  <th className="py-2.5 pl-4 pr-3 font-medium">File</th>
                  <th className="py-2.5 px-3 font-medium">Type</th>
                  <th className="py-2.5 px-3 text-right font-medium">Size</th>
                  <th className="py-2.5 px-3 font-medium">Status</th>
                  <th className="py-2.5 pl-3 pr-4 text-right font-medium">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {intakeItems.map((item) => (
                  <tr key={item.intake_id} className="hover:bg-[var(--fluent-layer-1-hover)]">
                    <td className="py-2.5 pl-4 pr-3">
                      <div className="flex items-center gap-2 min-w-0">
                        {item.kind === 'video' ? (
                          <FileVideo2
                            className="h-4 w-4 text-[var(--fluent-accent)] shrink-0"
                            aria-hidden="true"
                          />
                        ) : (
                          <FileAudio2
                            className="h-4 w-4 text-[var(--fluent-success)] shrink-0"
                            aria-hidden="true"
                          />
                        )}
                        <span className="font-medium text-foreground truncate max-w-[280px]">
                          {item.filename}
                        </span>
                      </div>
                    </td>
                    <td className="py-2.5 px-3 text-[12px] text-muted-foreground uppercase">
                      {item.format_detected || item.extension.replace('.', '')}
                    </td>
                    <td className="py-2.5 px-3 text-right fluent-tabular text-[12px] text-muted-foreground whitespace-nowrap">
                      {formatBytes(item.size_bytes)}
                    </td>
                    <td className="py-2.5 px-3">
                      <FluentStatusBadge
                        tone={
                          item.status === 'committed'
                            ? 'success'
                            : item.status === 'fixed'
                              ? 'info'
                              : 'neutral'
                        }
                      >
                        {item.status}
                      </FluentStatusBadge>
                    </td>
                    <td className="py-2.5 pl-3 pr-4 text-right whitespace-nowrap">
                      <div className="inline-flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => onOpenIntakeItem(item)}
                          className="fluent-btn-secondary h-[28px] px-2.5 text-[12px] cursor-pointer"
                        >
                          {item.kind === 'video' ? 'Stream Planner' : 'Tag & Fix'}
                        </button>
                        <a
                          href={getIntakeDownloadUrl(item.intake_id)}
                          download={item.filename}
                          className="fluent-btn-secondary h-[28px] w-[28px] inline-flex items-center justify-center"
                          aria-label={`Download ${item.filename}`}
                        >
                          <Download className="h-3.5 w-3.5" aria-hidden="true" />
                        </a>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}
