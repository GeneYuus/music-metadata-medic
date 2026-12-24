import {Search, X} from 'lucide-react';
import {useEffect, useRef} from 'react';
import type {AuditSummary, FilterType} from '../lib/api';
import {cn} from '../lib/utils';

interface FilterToolbarProps {
  activeFilter: FilterType;
  onFilterChange: (filter: FilterType) => void;
  searchQuery: string;
  onSearchChange: (q: string) => void;
  summary: AuditSummary | null;
  visibleCount: number;
  entityLabel: string;
}

const FILTER_OPTIONS: ReadonlyArray<{value: FilterType; label: string}> = [
  {value: 'all', label: 'All'},
  {value: 'split_album', label: 'Split Albums'},
  {value: 'artist_duplicate', label: 'Duplicate Artists'},
  {value: 'missing_album_artist', label: 'Missing Album Artist'},
];

export function FilterToolbar({
  activeFilter,
  onFilterChange,
  searchQuery,
  onSearchChange,
  summary,
  visibleCount,
  entityLabel,
}: FilterToolbarProps) {
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (
        event.key === '/' &&
        document.activeElement?.tagName !== 'INPUT' &&
        document.activeElement?.tagName !== 'TEXTAREA' &&
        document.activeElement?.tagName !== 'SELECT'
      ) {
        event.preventDefault();
        inputRef.current?.focus();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const getCount = (f: FilterType): number | null => {
    if (!summary) return null;
    if (f === 'all') return summary.total_albums;
    if (f === 'split_album') return summary.split_albums_count;
    if (f === 'artist_duplicate') return summary.duplicate_artist_groups_count;
    if (f === 'missing_album_artist') return summary.missing_album_artist_count;
    return null;
  };

  return (
    <div className="flex flex-col gap-3 border-b border-border-side pb-3.5 lg:flex-row lg:items-center lg:justify-between">
      {/* Segmented filter tabs */}
      <div
        role="tablist"
        aria-label="Filter audit findings"
        className="flex flex-wrap items-center gap-1"
      >
        {FILTER_OPTIONS.map((option) => {
          const isActive = activeFilter === option.value;
          const count = getCount(option.value);
          return (
            <button
              key={option.value}
              type="button"
              role="tab"
              aria-selected={isActive}
              onClick={() => onFilterChange(option.value)}
              className={cn(
                'archival-tab-transition inline-flex items-center gap-2 border px-3 py-1.5 text-[13px] whitespace-nowrap shrink-0 cursor-pointer',
                isActive
                  ? 'border-foreground bg-foreground text-accent-foreground font-medium'
                  : 'border-border-side bg-background text-foreground-secondary hover:border-border-strong hover:text-foreground',
              )}
            >
              <span>{option.label}</span>
              {count !== null && (
                <span
                  className={cn(
                    'font-mono text-[12px] tabular-nums',
                    isActive
                      ? 'text-accent-foreground/80'
                      : 'text-muted-foreground',
                  )}
                >
                  {count.toLocaleString()}
                </span>
              )}
            </button>
          );
        })}
      </div>

      {/* Live search + visible count */}
      <div className="flex items-center gap-4">
        <div className="relative flex-1 sm:w-72">
          <Search
            className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground"
            aria-hidden="true"
          />
          <input
            ref={inputRef}
            type="search"
            value={searchQuery}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Filter artists, albums, or paths"
            aria-label="Filter artists, albums, or paths"
            className="w-full border border-border-side bg-background py-1.5 pl-9 pr-8 text-[13px] text-foreground placeholder:text-muted-foreground focus:border-foreground"
          />
          {searchQuery && (
            <button
              type="button"
              onClick={() => onSearchChange('')}
              aria-label="Clear filter query"
              className="absolute right-2.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground cursor-pointer"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )}
        </div>
        <span className="hidden font-mono text-[12px] tabular-nums text-muted-foreground whitespace-nowrap shrink-0 sm:inline">
          {visibleCount.toLocaleString()} {entityLabel}
        </span>
      </div>
    </div>
  );
}
