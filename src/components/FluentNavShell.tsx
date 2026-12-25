import {
  Activity,
  Film,
  Inbox,
  Music2,
  Settings,
  type LucideIcon,
} from 'lucide-react';
import type {ReactNode} from 'react';
import {cn} from '../lib/utils';
import {MmLogo} from './MmLogo';

export type HubSection = 'intake' | 'video' | 'music' | 'jobs' | 'settings';

export interface NavBadgeCounts {
  intake?: number;
  video?: number;
  music?: number;
  jobs?: number;
}

interface NavItemDef {
  id: HubSection;
  label: string;
  shortLabel: string;
  icon: LucideIcon;
  badgeKey?: keyof NavBadgeCounts;
}

const NAV_ITEMS: NavItemDef[] = [
  {id: 'intake', label: 'Intake & Hub', shortLabel: 'Hub', icon: Inbox, badgeKey: 'intake'},
  {id: 'video', label: 'Movies & TV', shortLabel: 'Video', icon: Film, badgeKey: 'video'},
  {id: 'music', label: 'Music', shortLabel: 'Music', icon: Music2, badgeKey: 'music'},
  {id: 'jobs', label: 'Jobs & Rollback', shortLabel: 'Jobs', icon: Activity, badgeKey: 'jobs'},
  {id: 'settings', label: 'Settings & Integrations', shortLabel: 'Settings', icon: Settings},
];

export interface FluentNavShellProps {
  activeSection: HubSection;
  onSelectSection: (section: HubSection) => void;
  badges: NavBadgeCounts;
  topBar: ReactNode;
  children: ReactNode;
  overlay?: ReactNode;
}

export function FluentNavShell({
  activeSection,
  onSelectSection,
  badges,
  topBar,
  children,
  overlay,
}: FluentNavShellProps) {
  return (
    <div className="fluent-mica-canvas min-h-screen flex flex-col md:flex-row overflow-x-clip">
      {/* Desktop Left NavigationView Rail */}
      <aside
        aria-label="Primary navigation"
        className="hidden md:flex md:w-[244px] md:shrink-0 flex-col border-r border-border bg-[var(--fluent-canvas)]/75 sticky top-0 h-screen z-30"
      >
        <div className="h-[56px] px-4 flex items-center border-b border-border shrink-0">
          <button
            type="button"
            onClick={() => onSelectSection('intake')}
            className="inline-flex items-center text-left hover:opacity-90 transition-opacity cursor-pointer"
          >
            <MmLogo variant="lockup" size={20} />
          </button>
        </div>

        <nav className="flex-1 px-2.5 py-3 space-y-1 overflow-y-auto">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = activeSection === item.id;
            const count = item.badgeKey ? badges[item.badgeKey] : undefined;
            return (
              <button
                key={item.id}
                type="button"
                data-active={active ? 'true' : 'false'}
                aria-current={active ? 'page' : undefined}
                onClick={() => onSelectSection(item.id)}
                className={cn(
                  'fluent-nav-item w-full flex items-center justify-between gap-2.5 px-3 py-2.5 text-[13px] font-medium cursor-pointer text-left',
                  active
                    ? 'text-foreground'
                    : 'text-muted-foreground hover:text-foreground hover:bg-[var(--fluent-layer-1)]',
                )}
              >
                <span className="flex items-center gap-2.5 min-w-0">
                  <Icon
                    className={cn(
                      'h-4 w-4 shrink-0',
                      active ? 'text-[var(--fluent-accent)]' : 'text-muted-foreground',
                    )}
                    aria-hidden="true"
                  />
                  <span className="truncate">{item.label}</span>
                </span>
                {typeof count === 'number' && count > 0 && (
                  <span
                    className={cn(
                      'fluent-tabular text-[11px] font-medium px-2 py-0.5 rounded-full shrink-0',
                      active
                        ? 'bg-[var(--fluent-accent-surface)] text-[var(--fluent-accent)]'
                        : 'bg-[var(--fluent-layer-1-hover)] text-muted-foreground',
                    )}
                  >
                    {count}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        <div className="px-4 py-3 border-t border-border text-[11px] text-muted-foreground flex items-center justify-between">
          <span>Media Medic</span>
          <span className="fluent-tabular">Local Hub</span>
        </div>
      </aside>

      {/* Main Content Column */}
      <div className="flex-1 min-w-0 flex flex-col">
        {topBar}

        <main className="flex-1 min-w-0 px-4 sm:px-6 lg:px-7 py-5 pb-24 md:pb-8 max-w-[1440px] w-full mx-auto">
          {children}
        </main>
      </div>

      {/* Mobile Bottom Navigation Bar (<= 768px, compact height <= 15% viewport) */}
      <nav
        aria-label="Mobile navigation"
        className="md:hidden fixed bottom-0 inset-x-0 z-40 h-[58px] fluent-acrylic-bar border-t border-border px-1 flex items-center justify-around"
      >
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const active = activeSection === item.id;
          const count = item.badgeKey ? badges[item.badgeKey] : undefined;
          return (
            <button
              key={item.id}
              type="button"
              aria-current={active ? 'page' : undefined}
              onClick={() => onSelectSection(item.id)}
              className={cn(
                'relative flex flex-col items-center justify-center gap-0.5 min-w-[58px] h-[46px] px-1.5 rounded-[6px] text-[11px] font-medium cursor-pointer transition-colors',
                active
                  ? 'text-[var(--fluent-accent)] bg-[var(--fluent-accent-surface)]'
                  : 'text-muted-foreground hover:text-foreground',
              )}
            >
              <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span className="truncate max-w-[64px] leading-none">{item.shortLabel}</span>
              {typeof count === 'number' && count > 0 && (
                <span className="absolute top-1 right-1.5 fluent-tabular text-[9px] font-semibold px-1 rounded-full bg-[var(--fluent-accent)] text-[var(--fluent-accent-fg)] leading-[14px]">
                  {count > 99 ? '99+' : count}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      {overlay}
    </div>
  );
}
