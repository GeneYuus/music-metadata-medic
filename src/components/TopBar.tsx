import {
  CheckCircle2,
  ChevronDown,
  HardDrive,
  Moon,
  RefreshCw,
  Search,
  Sun,
  X,
} from 'lucide-react';
import {useEffect, useRef, useState, type FormEvent} from 'react';
import type {FluentThemeMode} from '../hooks/use-theme';
import type {SyncStatusResponse, SystemInfoResponse} from '../lib/api';
import {cn} from '../lib/utils';
import {MmLogo} from './MmLogo';

export interface TopBarProps {
  searchQuery: string;
  onSearchChange: (next: string) => void;
  onInspectServerPath: (path: string) => Promise<void>;
  inspectingPath: boolean;
  themeMode: FluentThemeMode;
  onToggleTheme: () => void;
  systemInfo: SystemInfoResponse | null;
  syncStatus: SyncStatusResponse | null;
  refreshingJellyfin: boolean;
  syncingArr: boolean;
  markingControl4: boolean;
  onRefreshJellyfin: (scope: 'music' | 'video') => void;
  onSyncArr: () => void;
  onMarkControl4Scanned: () => void;
}

function formatCompactGb(val: number | null | undefined): string {
  if (val === null || val === undefined) return '—';
  return `${val.toFixed(0)} GB`;
}

export function TopBar({
  searchQuery,
  onSearchChange,
  onInspectServerPath,
  inspectingPath,
  themeMode,
  onToggleTheme,
  systemInfo,
  syncStatus,
  refreshingJellyfin,
  syncingArr,
  markingControl4,
  onRefreshJellyfin,
  onSyncArr,
  onMarkControl4Scanned,
}: TopBarProps) {
  const [jfMenuOpen, setJfMenuOpen] = useState(false);
  const jfMenuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!jfMenuOpen) return;
    const handleOutside = (event: MouseEvent) => {
      if (jfMenuRef.current && !jfMenuRef.current.contains(event.target as Node)) {
        setJfMenuOpen(false);
      }
    };
    const handleEsc = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setJfMenuOpen(false);
    };
    document.addEventListener('mousedown', handleOutside);
    document.addEventListener('keydown', handleEsc);
    return () => {
      document.removeEventListener('mousedown', handleOutside);
      document.removeEventListener('keydown', handleEsc);
    };
  }, [jfMenuOpen]);

  const trimmed = searchQuery.trim();
  const looksLikeServerPath =
    trimmed.startsWith('/media/') || trimmed.startsWith('/staging/');

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (looksLikeServerPath) {
      void onInspectServerPath(trimmed);
    }
  };

  const jfStatus = systemInfo?.integrations.jellyfin.status;
  const jfScanning = syncStatus?.jellyfin_scan_state === 'Running';
  const radarrConnected = systemInfo?.integrations.radarr.status === 'connected';
  const sonarrConnected = systemInfo?.integrations.sonarr.status === 'connected';
  const c4Pending = syncStatus?.control4_dirty_count ?? 0;
  const c4Dirty = Boolean(syncStatus?.control4_dirty || c4Pending > 0);

  const dDriveFree =
    systemInfo?.roots.movies.free_space_gb ??
    systemInfo?.roots.music.free_space_gb ??
    systemInfo?.roots.tv.free_space_gb;
  const cDriveFree = systemInfo?.roots.staging.free_space_gb;

  return (
    <header className="sticky top-0 z-30 fluent-acrylic-bar border-b border-border">
      <div className="px-4 sm:px-6 lg:px-7 py-2.5 flex flex-wrap items-center justify-between gap-2.5 max-w-[1440px] mx-auto">
        {/* Mobile Brand Lockup + Global Search / Quick Path Bar */}
        <div className="flex items-center gap-3 flex-1 min-w-[220px] max-w-[520px]">
          <span className="md:hidden shrink-0">
            <MmLogo variant="mark" size={18} label="Media Medic" />
          </span>

          <form onSubmit={handleSubmit} className="relative flex-1 min-w-0 flex items-center">
            <Search
              className="pointer-events-none absolute left-3 h-3.5 w-3.5 text-muted-foreground"
              aria-hidden="true"
            />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => onSearchChange(e.target.value)}
              placeholder="Filter library or paste /media/... path"
              aria-label="Filter library or inspect server path"
              className="fluent-input w-full h-[34px] pl-8.5 pr-20 text-[13px] placeholder:text-muted-foreground"
            />
            {searchQuery && (
              <div className="absolute right-1.5 flex items-center gap-1">
                {looksLikeServerPath && (
                  <button
                    type="submit"
                    disabled={inspectingPath}
                    className="fluent-btn-primary px-2 py-0.5 text-[11px] whitespace-nowrap cursor-pointer disabled:opacity-50"
                  >
                    {inspectingPath ? 'Probing…' : 'Inspect'}
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => onSearchChange('')}
                  aria-label="Clear search"
                  className="p-1 text-muted-foreground hover:text-foreground rounded cursor-pointer"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            )}
          </form>
        </div>

        {/* Live Integration Status Strip & Theme Switch */}
        <div className="flex items-center gap-2 overflow-x-auto max-w-full py-0.5">
          {/* Jellyfin Status + 1-Click Refresh Dropdown */}
          <div className="relative shrink-0" ref={jfMenuRef}>
            <button
              type="button"
              onClick={() => setJfMenuOpen((prev) => !prev)}
              disabled={refreshingJellyfin}
              className="fluent-btn-secondary h-[32px] px-2.5 inline-flex items-center gap-1.5 text-[12px] whitespace-nowrap cursor-pointer"
            >
              <span
                className={cn(
                  'h-2 w-2 rounded-full shrink-0',
                  jfStatus === 'connected'
                    ? 'bg-[var(--fluent-success)]'
                    : jfStatus === 'unreachable'
                      ? 'bg-[var(--fluent-danger)]'
                      : 'bg-muted-foreground/50',
                )}
                aria-hidden="true"
              />
              <span>{jfScanning ? 'Jellyfin Scanning' : 'Jellyfin'}</span>
              <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
            </button>

            {jfMenuOpen && (
              <div
                role="menu"
                className="fluent-acrylic absolute right-0 mt-1.5 w-[184px] rounded-[10px] p-1 z-50"
              >
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setJfMenuOpen(false);
                    onRefreshJellyfin('music');
                  }}
                  className="w-full text-left px-3 py-2 text-[12px] rounded-[6px] text-foreground hover:bg-[var(--fluent-layer-1-hover)] cursor-pointer flex items-center justify-between"
                >
                  <span>Refresh Music</span>
                  <RefreshCw className="h-3 w-3 text-muted-foreground" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setJfMenuOpen(false);
                    onRefreshJellyfin('video');
                  }}
                  className="w-full text-left px-3 py-2 text-[12px] rounded-[6px] text-foreground hover:bg-[var(--fluent-layer-1-hover)] cursor-pointer flex items-center justify-between"
                >
                  <span>Refresh Movies &amp; TV</span>
                  <RefreshCw className="h-3 w-3 text-muted-foreground" aria-hidden="true" />
                </button>
              </div>
            )}
          </div>

          {/* Radarr & Sonarr Status + 1-Click Sync Arr */}
          <button
            type="button"
            onClick={onSyncArr}
            disabled={syncingArr}
            title="Sync Radarr and Sonarr metadata"
            className="fluent-btn-secondary h-[32px] px-2.5 inline-flex items-center gap-1.5 text-[12px] whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-60"
          >
            <span className="inline-flex items-center gap-1" aria-hidden="true">
              <span
                className={cn(
                  'h-2 w-2 rounded-full',
                  radarrConnected ? 'bg-[var(--fluent-success)]' : 'bg-muted-foreground/50',
                )}
              />
              <span
                className={cn(
                  'h-2 w-2 rounded-full',
                  sonarrConnected ? 'bg-[var(--fluent-success)]' : 'bg-muted-foreground/50',
                )}
              />
            </span>
            <span>{syncingArr ? 'Syncing Arr…' : 'Sync Arr'}</span>
          </button>

          {/* Control4 SMB Status + 1-Click Mark Scanned */}
          <button
            type="button"
            onClick={onMarkControl4Scanned}
            disabled={markingControl4}
            title={
              c4Dirty
                ? 'Click to rebuild Control4 Music DB (MM_Clean_Music.c4p)'
                : 'Control4 Music DB synced (click to rebuild)'
            }
            className={cn(
              'h-[32px] px-2.5 inline-flex items-center gap-1.5 text-[12px] rounded-[6px] border whitespace-nowrap shrink-0 cursor-pointer transition-colors',
              c4Dirty
                ? 'bg-[var(--fluent-warning-surface)] border-[var(--fluent-warning-border)] text-[var(--fluent-warning)] font-medium'
                : 'fluent-btn-secondary text-muted-foreground hover:text-foreground',
            )}
          >
            <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>
              {markingControl4
                ? 'Updating…'
                : c4Dirty
                  ? `C4: ${c4Pending || 1} pending`
                  : 'C4 Synced'}
            </span>
          </button>

          {/* Compact Drive Headroom Readout (D: and C:) */}
          <div
            className="hidden xl:inline-flex items-center gap-2.5 h-[32px] px-2.5 rounded-[6px] border border-border bg-[var(--fluent-layer-1)] text-[11px] text-muted-foreground shrink-0"
            title="Free headroom on D:\Jellymedia and C:\Temp (/staging)"
          >
            <HardDrive className="h-3.5 w-3.5 text-muted-foreground shrink-0" aria-hidden="true" />
            <span>
              D:{' '}
              <strong className="fluent-tabular font-medium text-foreground">
                {formatCompactGb(dDriveFree)}
              </strong>
            </span>
            <span className="text-border-strong" aria-hidden="true">
              /
            </span>
            <span>
              C:{' '}
              <strong className="fluent-tabular font-medium text-foreground">
                {formatCompactGb(cDriveFree)}
              </strong>
            </span>
          </div>

          {/* Mica Dark / Light Mode Toggle */}
          <button
            type="button"
            onClick={onToggleTheme}
            aria-label={themeMode === 'dark' ? 'Switch to Mica Light mode' : 'Switch to Mica Dark mode'}
            title={themeMode === 'dark' ? 'Switch to Mica Light mode' : 'Switch to Mica Dark mode'}
            className="fluent-btn-secondary h-[32px] w-[32px] inline-flex items-center justify-center shrink-0 cursor-pointer"
          >
            {themeMode === 'dark' ? (
              <Sun className="h-4 w-4 text-foreground" aria-hidden="true" />
            ) : (
              <Moon className="h-4 w-4 text-foreground" aria-hidden="true" />
            )}
          </button>
        </div>
      </div>
    </header>
  );
}
