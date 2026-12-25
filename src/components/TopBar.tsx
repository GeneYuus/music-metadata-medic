import {RefreshCw} from 'lucide-react';
import type {ScanRunStatus} from '../lib/api';
import {THEME_MODES, type ResolvedTheme, type ThemeMode} from '../lib/tokens';
import {cn} from '../lib/utils';
import {MmLogo} from './MmLogo';

export type AppSection = 'music' | 'video';
export type MusicView = 'folders' | 'audit' | 'triage' | 'apply' | 'history' | 'aliases';
export type ArchiveView = MusicView;

interface TopBarProps {
  activeSection: AppSection;
  onSectionChange: (section: AppSection) => void;
  themeMode: ThemeMode;
  resolvedTheme: ResolvedTheme;
  onThemeChange: (mode: ThemeMode) => void;
  scanStatus: ScanRunStatus | null;
  musicScanning: boolean;
  systemRefreshing: boolean;
  onTriggerMusicScan: () => void;
  onRefreshSystemInfo: () => void;
}

export function TopBar({
  activeSection,
  onSectionChange,
  themeMode,
  resolvedTheme,
  onThemeChange,
  scanStatus,
  musicScanning,
  systemRefreshing,
  onTriggerMusicScan,
  onRefreshSystemInfo,
}: TopBarProps) {
  const isScanning = musicScanning || scanStatus?.status === 'running';
  const progressPct =
    scanStatus?.status === 'running' && scanStatus.total_files > 0
      ? Math.min(
          100,
          Math.round((scanStatus.scanned_files / scanStatus.total_files) * 100),
        )
      : null;

  return (
    <header className="sticky top-0 z-30 border-b border-border-side bg-background">
      <div className="archival-rail flex h-[56px] items-center justify-between gap-4 sm:gap-8">
        {/* Zone 1: Pure fused MM architectural monogram */}
        <a
          href="#top"
          aria-label="MM — Media Medic — back to top"
          title="MM — Media Medic"
          onClick={(e) => {
            e.preventDefault();
            window.scrollTo({top: 0, behavior: 'auto'});
          }}
          className="inline-flex h-9 items-center text-foreground transition-opacity hover:opacity-75 whitespace-nowrap shrink-0"
        >
          <MmLogo variant="mark" size={22} />
        </a>

        {/* Zone 2: Clean top-level separation between Music and Movies & TV */}
        <nav
          aria-label="Primary sections"
          className="flex min-w-0 items-center gap-5 sm:gap-7 overflow-x-auto"
        >
          <button
            type="button"
            onClick={() => onSectionChange('music')}
            aria-current={activeSection === 'music' ? 'page' : undefined}
            className={cn(
              'archival-tab-transition py-1 text-[13px] whitespace-nowrap shrink-0 border-b cursor-pointer',
              activeSection === 'music'
                ? 'border-foreground font-medium text-foreground'
                : 'border-transparent text-muted-foreground hover:text-foreground',
            )}
          >
            Music
          </button>

          <button
            type="button"
            onClick={() => onSectionChange('video')}
            aria-current={activeSection === 'video' ? 'page' : undefined}
            className={cn(
              'archival-tab-transition py-1 text-[13px] whitespace-nowrap shrink-0 border-b cursor-pointer',
              activeSection === 'video'
                ? 'border-foreground font-medium text-foreground'
                : 'border-transparent text-muted-foreground hover:text-foreground',
            )}
          >
            Movies &amp; TV
          </button>

          <span
            aria-hidden="true"
            className="hidden h-3.5 w-px bg-border sm:inline-block shrink-0"
          />

          <label className="hidden sm:flex items-center gap-2 text-[13px] text-muted-foreground whitespace-nowrap shrink-0">
            <span className="sr-only">Theme palette</span>
            <select
              aria-label="Theme palette"
              value={themeMode}
              onChange={(e) => onThemeChange(e.target.value as ThemeMode)}
              className="bg-transparent py-1 pr-1 text-[13px] text-foreground-secondary hover:text-foreground cursor-pointer focus-visible:outline-2"
            >
              {THEME_MODES.map((opt) => (
                <option
                  key={opt.value}
                  value={opt.value}
                  className="bg-background text-foreground"
                >
                  {opt.value === 'twilight' || opt.value === 'system'
                    ? `${opt.label} (${resolvedTheme})`
                    : opt.label}
                </option>
              ))}
            </select>
          </label>
        </nav>

        {/* Zone 3: Single contextual primary action */}
        <div className="flex items-center shrink-0">
          {activeSection === 'music' ? (
            <button
              type="button"
              aria-label="Scan music library"
              onClick={onTriggerMusicScan}
              disabled={isScanning}
              className={cn(
                'archival-tab-transition inline-flex items-center gap-2 border px-3.5 py-1.5 text-[13px] font-medium whitespace-nowrap shrink-0 cursor-pointer',
                'border-accent bg-accent text-accent-foreground hover:opacity-90 disabled:opacity-60 disabled:cursor-wait',
              )}
            >
              <RefreshCw
                className={cn('h-3.5 w-3.5', isScanning && 'animate-spin')}
                aria-hidden="true"
              />
              <span className="tabular-nums">
                {isScanning
                  ? progressPct !== null
                    ? `Scanning ${progressPct}%`
                    : 'Scanning…'
                  : 'Scan Music'}
              </span>
            </button>
          ) : (
            <button
              type="button"
              aria-label="Refresh video runtime status"
              onClick={onRefreshSystemInfo}
              disabled={systemRefreshing}
              className={cn(
                'archival-tab-transition inline-flex items-center gap-2 border px-3.5 py-1.5 text-[13px] font-medium whitespace-nowrap shrink-0 cursor-pointer',
                'border-accent bg-accent text-accent-foreground hover:opacity-90 disabled:opacity-60 disabled:cursor-wait',
              )}
            >
              <RefreshCw
                className={cn('h-3.5 w-3.5', systemRefreshing && 'animate-spin')}
                aria-hidden="true"
              />
              <span>{systemRefreshing ? 'Refreshing…' : 'Refresh Status'}</span>
            </button>
          )}
        </div>
      </div>

      {/* Mobile theme selector rail — kept well under 15% sticky height cap */}
      <div className="border-t border-border-side sm:hidden">
        <div className="archival-rail flex items-center justify-between py-1.5">
          <span className="text-[12px] text-muted-foreground">
            {activeSection === 'music' ? 'Music workspace' : 'Movies & TV workspace'}
          </span>
          <select
            aria-label="Theme palette"
            value={themeMode}
            onChange={(e) => onThemeChange(e.target.value as ThemeMode)}
            className="bg-transparent text-[12px] text-foreground-secondary"
          >
            {THEME_MODES.map((opt) => (
              <option
                key={opt.value}
                value={opt.value}
                className="bg-background text-foreground"
              >
                Theme: {opt.label}
              </option>
            ))}
          </select>
        </div>
      </div>
    </header>
  );
}
