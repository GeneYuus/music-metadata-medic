import {RefreshCw} from 'lucide-react';
import type {ScanRunStatus} from '../lib/api';
import {THEME_MODES, type ResolvedTheme, type ThemeMode} from '../lib/tokens';
import {cn} from '../lib/utils';
import {MmmLogo} from './MmmLogo';

export type ArchiveView = 'audit' | 'triage' | 'apply' | 'history' | 'aliases';

interface TopBarProps {
  activeView: ArchiveView;
  onViewChange: (view: ArchiveView) => void;
  pendingProposalsCount?: number;
  readyToApplyCount?: number;
  mountMode?: 'read-only' | 'read-write';
  themeMode: ThemeMode;
  resolvedTheme: ResolvedTheme;
  onThemeChange: (mode: ThemeMode) => void;
  scanStatus: ScanRunStatus | null;
  onTriggerScan: () => void;
}

export function TopBar({
  activeView,
  onViewChange,
  pendingProposalsCount = 0,
  readyToApplyCount = 0,
  mountMode = 'read-only',
  themeMode,
  resolvedTheme,
  onThemeChange,
  scanStatus,
  onTriggerScan,
}: TopBarProps) {
  const isScanning = scanStatus?.status === 'running';
  const progressPct =
    isScanning && scanStatus && scanStatus.total_files > 0
      ? Math.min(
          100,
          Math.round((scanStatus.scanned_files / scanStatus.total_files) * 100),
        )
      : null;

  return (
    <header className="sticky top-0 z-30 border-b border-border-side bg-background">
      <div className="archival-rail flex h-[56px] items-center justify-between gap-4 sm:gap-8">
        {/* Zone 1: Pure typographic merged MMM monogram */}
        <a
          href="#top"
          aria-label="Music Metadata Medic — back to top"
          title="Music Metadata Medic"
          onClick={(e) => {
            e.preventDefault();
            window.scrollTo({top: 0, behavior: 'auto'});
          }}
          className="inline-flex h-9 items-center text-foreground transition-opacity hover:opacity-75 whitespace-nowrap shrink-0"
        >
          <MmmLogo variant="mark" size={22} />
        </a>

        {/* Zone 2: 5 concise single-line archival nav links + quiet palette selector */}
        <nav
          aria-label="Primary navigation"
          className="flex min-w-0 items-center gap-4 sm:gap-6 overflow-x-auto"
        >
          <button
            type="button"
            onClick={() => onViewChange('audit')}
            aria-current={activeView === 'audit' ? 'page' : undefined}
            className={cn(
              'archival-tab-transition py-1 text-[13px] whitespace-nowrap shrink-0 border-b cursor-pointer',
              activeView === 'audit'
                ? 'border-foreground font-medium text-foreground'
                : 'border-transparent text-muted-foreground hover:text-foreground',
            )}
          >
            Audit
          </button>

          <button
            type="button"
            onClick={() => onViewChange('triage')}
            aria-current={activeView === 'triage' ? 'page' : undefined}
            className={cn(
              'archival-tab-transition inline-flex items-baseline gap-1.5 py-1 text-[13px] whitespace-nowrap shrink-0 border-b cursor-pointer',
              activeView === 'triage'
                ? 'border-foreground font-medium text-foreground'
                : 'border-transparent text-muted-foreground hover:text-foreground',
            )}
          >
            <span>Triage</span>
            {pendingProposalsCount > 0 && (
              <span className="font-mono text-[12px] tabular-nums text-muted-foreground">
                {pendingProposalsCount}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => onViewChange('apply')}
            aria-current={activeView === 'apply' ? 'page' : undefined}
            className={cn(
              'archival-tab-transition inline-flex items-baseline gap-1.5 py-1 text-[13px] whitespace-nowrap shrink-0 border-b cursor-pointer',
              activeView === 'apply'
                ? 'border-foreground font-medium text-foreground'
                : 'border-transparent text-muted-foreground hover:text-foreground',
            )}
          >
            <span>Apply</span>
            {readyToApplyCount > 0 && (
              <span className="font-mono text-[12px] tabular-nums text-muted-foreground">
                {readyToApplyCount}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => onViewChange('history')}
            aria-current={activeView === 'history' ? 'page' : undefined}
            className={cn(
              'archival-tab-transition py-1 text-[13px] whitespace-nowrap shrink-0 border-b cursor-pointer',
              activeView === 'history'
                ? 'border-foreground font-medium text-foreground'
                : 'border-transparent text-muted-foreground hover:text-foreground',
            )}
          >
            History
          </button>

          <button
            type="button"
            onClick={() => onViewChange('aliases')}
            aria-current={activeView === 'aliases' ? 'page' : undefined}
            className={cn(
              'archival-tab-transition py-1 text-[13px] whitespace-nowrap shrink-0 border-b cursor-pointer',
              activeView === 'aliases'
                ? 'border-foreground font-medium text-foreground'
                : 'border-transparent text-muted-foreground hover:text-foreground',
            )}
          >
            Aliases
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

        {/* Zone 3: Single primary action */}
        <div className="flex items-center shrink-0">
          <button
            type="button"
            aria-label="Scan music library"
            onClick={onTriggerScan}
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
                : 'Scan Library'}
            </span>
          </button>
        </div>
      </div>

      {/* Mobile theme selector rail — locked to exact --page-gutter and well under 15% sticky cap */}
      <div className="border-t border-border-side sm:hidden">
        <div className="archival-rail flex items-center justify-between py-1.5">
          <span className="text-[12px] text-muted-foreground">
            {mountMode === 'read-write' ? 'Read-write ready' : 'Read-only audit'}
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
