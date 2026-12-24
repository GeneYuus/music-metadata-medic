import {RefreshCw} from 'lucide-react';
import type {ScanRunStatus} from '../lib/api';
import {THEME_MODES, type ResolvedTheme, type ThemeMode} from '../lib/tokens';
import {cn} from '../lib/utils';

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
    <header className="sticky top-0 z-30 border-b border-border archival-frosted">
      <div className="mx-auto flex max-w-[1360px] items-center justify-between gap-8 px-6 py-3.5 sm:px-8">
        {/* Zone 1: Single-line archival wordmark */}
        <a
          href="#top"
          onClick={(e) => {
            e.preventDefault();
            window.scrollTo({top: 0, behavior: 'auto'});
          }}
          className="text-[15px] font-semibold tracking-tight text-foreground whitespace-nowrap shrink-0"
        >
          music-curator
        </a>

        {/* Zone 2: Confirmed 5 concise single-line archival nav links + palette switcher */}
        <nav
          aria-label="Primary navigation"
          className="flex items-center gap-6 overflow-x-auto"
        >
          <button
            type="button"
            onClick={() => onViewChange('audit')}
            aria-current={activeView === 'audit' ? 'page' : undefined}
            className={cn(
              'py-1 text-[13px] transition-colors whitespace-nowrap shrink-0 border-b cursor-pointer',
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
              'inline-flex items-baseline gap-1.5 py-1 text-[13px] transition-colors whitespace-nowrap shrink-0 border-b cursor-pointer',
              activeView === 'triage'
                ? 'border-foreground font-medium text-foreground'
                : 'border-transparent text-muted-foreground hover:text-foreground',
            )}
          >
            <span>Triage</span>
            {pendingProposalsCount > 0 && (
              <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
                {pendingProposalsCount}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => onViewChange('apply')}
            aria-current={activeView === 'apply' ? 'page' : undefined}
            className={cn(
              'inline-flex items-baseline gap-1.5 py-1 text-[13px] transition-colors whitespace-nowrap shrink-0 border-b cursor-pointer',
              activeView === 'apply'
                ? 'border-foreground font-medium text-foreground'
                : 'border-transparent text-muted-foreground hover:text-foreground',
            )}
          >
            <span>Apply</span>
            {readyToApplyCount > 0 && (
              <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
                {readyToApplyCount}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => onViewChange('history')}
            aria-current={activeView === 'history' ? 'page' : undefined}
            className={cn(
              'py-1 text-[13px] transition-colors whitespace-nowrap shrink-0 border-b cursor-pointer',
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
              'py-1 text-[13px] transition-colors whitespace-nowrap shrink-0 border-b cursor-pointer',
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
            onClick={onTriggerScan}
            disabled={isScanning}
            className={cn(
              'inline-flex items-center gap-2 border px-4 py-2 text-[13px] font-medium transition-colors whitespace-nowrap shrink-0 cursor-pointer',
              'border-accent bg-accent text-accent-foreground hover:opacity-90 disabled:opacity-60 disabled:cursor-wait',
            )}
          >
            <RefreshCw
              className={cn('h-3.5 w-3.5', isScanning && 'animate-spin')}
              aria-hidden="true"
            />
            <span>
              {isScanning
                ? progressPct !== null
                  ? `Scanning ${progressPct}%`
                  : 'Scanning…'
                : 'Scan Library'}
            </span>
          </button>
        </div>
      </div>

      {/* Mobile theme selector row (compact, stays well under 15% mobile sticky cap) */}
      <div className="flex items-center justify-between border-t border-border px-6 py-1.5 sm:hidden">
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
    </header>
  );
}
