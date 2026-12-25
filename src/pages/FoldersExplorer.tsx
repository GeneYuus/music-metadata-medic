import {ChevronDown, ChevronRight, RefreshCw, Search} from 'lucide-react';
import {useMemo, useState} from 'react';
import type {
  FolderRole,
  FolderRoleFilter,
  MusicFolderRecord,
  MusicFoldersResponse,
  MusicScanResponse,
  SystemInfoResponse,
} from '../lib/api';
import {cn} from '../lib/utils';

interface FoldersExplorerProps {
  systemInfo: SystemInfoResponse | null;
  foldersResponse: MusicFoldersResponse | null;
  lastScan: MusicScanResponse | null;
  roleFilter: FolderRoleFilter;
  onRoleFilterChange: (role: FolderRoleFilter) => void;
  searchQuery: string;
  onSearchChange: (q: string) => void;
  loading: boolean;
  scanning: boolean;
  onTriggerScan: () => void;
}

const ROLE_LABELS: Record<FolderRole, string> = {
  ROOT_CONTAINER: 'Root',
  ARTIST_CONTAINER: 'Artist Container',
  BOX_SET_ROOT: 'Box Set',
  DISC_SUBFOLDER: 'Disc Subfolder',
  ALBUM_ROOT: 'Album Root',
  DUMP_OR_SINGLES_CONTAINER: 'Dump / Singles',
};

const ROLE_FILTERS: Array<{value: FolderRoleFilter; label: string}> = [
  {value: 'ALL', label: 'All Folders'},
  {value: 'BOX_SET_ROOT', label: 'Box Sets'},
  {value: 'ALBUM_ROOT', label: 'Album Roots'},
  {value: 'DISC_SUBFOLDER', label: 'Disc Subfolders'},
  {value: 'ARTIST_CONTAINER', label: 'Artist Containers'},
  {value: 'DUMP_OR_SINGLES_CONTAINER', label: 'Dump / Singles'},
];

function formatGb(val: number | null | undefined): string {
  if (val === null || val === undefined) return 'Unmounted';
  return `${val.toLocaleString(undefined, {minimumFractionDigits: 1, maximumFractionDigits: 1})} GB`;
}

function formatCohesionLabel(status: string): {label: string; toneClass: string} {
  if (status === 'cohesive') {
    return {label: 'Cohesive', toneClass: 'text-success'};
  }
  if (status === 'split_risk') {
    return {label: 'Tag Split Risk', toneClass: 'text-warning'};
  }
  if (status === 'empty') {
    return {label: 'Empty', toneClass: 'text-muted-foreground'};
  }
  return {label: 'Container', toneClass: 'text-muted-foreground'};
}

export function FoldersExplorer({
  systemInfo,
  foldersResponse,
  lastScan,
  roleFilter,
  onRoleFilterChange,
  searchQuery,
  onSearchChange,
  loading,
  scanning,
  onTriggerScan,
}: FoldersExplorerProps) {
  const [expandedPaths, setExpandedPaths] = useState<Set<string>>(() => new Set());

  const items = foldersResponse?.items ?? [];
  const roleCounts = foldersResponse?.role_counts ?? {};
  const musicRootInfo = systemInfo?.roots.music;

  const childrenByParent = useMemo(() => {
    const map = new Map<string, MusicFolderRecord[]>();
    for (const f of items) {
      if (!f.parent_rel_path) continue;
      const list = map.get(f.parent_rel_path) ?? [];
      list.push(f);
      map.set(f.parent_rel_path, list);
    }
    return map;
  }, [items]);

  const totalFoldersCount = useMemo(
    () => Object.values(roleCounts).reduce((sum, n) => sum + n, 0),
    [roleCounts],
  );

  const totalAppleDouble = useMemo(
    () => items.reduce((sum, f) => sum + f.appledouble_count, 0),
    [items],
  );

  const toggleExpand = (relPath: string) => {
    setExpandedPaths((prev) => {
      const next = new Set(prev);
      if (next.has(relPath)) next.delete(relPath);
      else next.add(relPath);
      return next;
    });
  };

  return (
    <section aria-label="Music Folder Sovereignty Explorer" className="space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-end justify-between gap-4 border-b border-border pb-4">
        <div className="space-y-1">
          <h1 className="text-[20px] font-semibold tracking-tight text-foreground">
            Folder Sovereignty
          </h1>
          <p className="text-[13px] text-muted-foreground max-w-[70ch]">
            Directory layout under{' '}
            <code className="font-mono text-[12px] text-foreground-secondary">
              {musicRootInfo?.path ?? '/media/music'}
            </code>{' '}
            is the authoritative boundary for album clusters and box sets. Embedded tags are secondary.
          </p>
        </div>

        <button
          type="button"
          onClick={onTriggerScan}
          disabled={scanning}
          className="inline-flex items-center gap-2 border border-border bg-background px-3.5 py-2 text-[12px] font-medium text-foreground hover:border-border-strong transition-colors whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-50"
        >
          <RefreshCw
            className={cn('h-3.5 w-3.5', scanning && 'animate-spin')}
            aria-hidden="true"
          />
          <span>{scanning ? 'Scanning Folders…' : 'Rescan Folder Tree'}</span>
        </button>
      </div>

      {/* Music Storage & Classification KPI Strip */}
      <div className="archival-card grid grid-cols-2 bg-surface sm:grid-cols-5 divide-y sm:divide-y-0 sm:divide-x divide-border-side">
        <div className="px-4 py-3 space-y-0.5">
          <p className="text-[12px] text-muted-foreground">Music Root Free</p>
          <p className="font-mono text-[18px] font-medium tabular-nums text-foreground">
            {formatGb(musicRootInfo?.free_space_gb)}
          </p>
          <p className="text-[11px] text-muted-foreground">
            {musicRootInfo?.exists
              ? musicRootInfo.writable
                ? 'Mounted read-write'
                : 'Mounted read-only'
              : 'Path not mounted'}
          </p>
        </div>
        <div className="px-4 py-3 space-y-0.5">
          <p className="text-[12px] text-muted-foreground">Classified Folders</p>
          <p className="font-mono text-[18px] font-medium tabular-nums text-foreground">
            {totalFoldersCount.toLocaleString()}
          </p>
          <p className="text-[11px] text-muted-foreground font-mono tabular-nums">
            {lastScan ? `${lastScan.tracks_indexed.toLocaleString()} tracks` : 'Ready to scan'}
          </p>
        </div>
        <div className="px-4 py-3 space-y-0.5">
          <p className="text-[12px] text-muted-foreground">Box Sets</p>
          <p className="font-mono text-[18px] font-medium tabular-nums text-foreground">
            {(roleCounts.BOX_SET_ROOT ?? 0).toLocaleString()}
          </p>
          <p className="text-[11px] text-muted-foreground">Unified single cluster</p>
        </div>
        <div className="px-4 py-3 space-y-0.5">
          <p className="text-[12px] text-muted-foreground">Album Roots</p>
          <p className="font-mono text-[18px] font-medium tabular-nums text-foreground">
            {(roleCounts.ALBUM_ROOT ?? 0).toLocaleString()}
          </p>
          <p className="text-[11px] text-muted-foreground">Atomic album units</p>
        </div>
        <div className="px-4 py-3 space-y-0.5 col-span-2 sm:col-span-1">
          <p className="text-[12px] text-muted-foreground">AppleDouble Skipped</p>
          <p className="font-mono text-[18px] font-medium tabular-nums text-foreground">
            {(lastScan?.appledouble_ignored ?? totalAppleDouble).toLocaleString()}
          </p>
          <p className="text-[11px] text-muted-foreground">._* &amp; OS junk ignored</p>
        </div>
      </div>

      {/* Role Filter Bar + Search */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div
          role="tablist"
          aria-label="Filter by folder role"
          className="inline-flex flex-wrap items-center border border-border-side bg-surface p-0.5 gap-0.5"
        >
          {ROLE_FILTERS.map((opt) => {
            const count =
              opt.value === 'ALL'
                ? totalFoldersCount
                : (roleCounts[opt.value] ?? 0);
            const active = roleFilter === opt.value;
            return (
              <button
                key={opt.value}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => onRoleFilterChange(opt.value)}
                className={cn(
                  'archival-tab-transition inline-flex items-baseline gap-1.5 px-2.5 py-1.5 text-[12px] whitespace-nowrap cursor-pointer',
                  active
                    ? 'bg-background font-medium text-foreground'
                    : 'text-muted-foreground hover:text-foreground',
                )}
              >
                <span>{opt.label}</span>
                <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
                  {count}
                </span>
              </button>
            );
          })}
        </div>

        <label className="relative flex-1 min-w-[220px] max-w-[340px]">
          <span className="sr-only">Search folders</span>
          <Search
            className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground"
            aria-hidden="true"
          />
          <input
            type="search"
            value={searchQuery}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Filter path, artist, album, catalog ID…"
            className="w-full border border-border-side bg-background py-1.5 pl-8 pr-3 text-[13px] text-foreground placeholder:text-muted-foreground focus-visible:outline-2"
          />
        </label>
      </div>

      {/* Folder Tree Table / Empty / Loading States */}
      {loading ? (
        <div className="space-y-2" aria-busy="true">
          {Array.from({length: 5}).map((_, i) => (
            <div key={i} className="archival-card h-[44px] bg-surface" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <div className="archival-card bg-surface px-6 py-10 text-center space-y-3">
          <p className="text-[14px] font-medium text-foreground">
            {totalFoldersCount === 0
              ? 'No music folders scanned yet'
              : 'No folders match the active role or search filter'}
          </p>
          <p className="text-[13px] text-muted-foreground max-w-[56ch] mx-auto">
            {totalFoldersCount === 0
              ? `Run a read-only folder scan against ${musicRootInfo?.path ?? '/media/music'} to classify Artist Containers, Box Sets, Album Roots, Disc Subfolders, and Dump Containers.`
              : 'Try switching back to All Folders or clearing your search query.'}
          </p>
          <div className="pt-1 flex items-center justify-center gap-3">
            {totalFoldersCount === 0 ? (
              <button
                type="button"
                onClick={onTriggerScan}
                disabled={scanning}
                className="border border-accent bg-accent px-4 py-2 text-[13px] font-medium text-accent-foreground hover:opacity-90 cursor-pointer disabled:opacity-50"
              >
                {scanning ? 'Scanning…' : 'Scan Music Root'}
              </button>
            ) : (
              <button
                type="button"
                onClick={() => {
                  onRoleFilterChange('ALL');
                  onSearchChange('');
                }}
                className="border border-border bg-background px-3.5 py-1.5 text-[12px] font-medium text-foreground hover:border-border-strong cursor-pointer"
              >
                Reset Filters
              </button>
            )}
          </div>
        </div>
      ) : (
        <div className="border border-border-side bg-background overflow-x-auto">
          <table className="w-full border-collapse text-left text-[13px]">
            <thead>
              <tr className="border-b border-border bg-surface text-[12px] text-muted-foreground">
                <th className="py-2.5 pl-4 pr-3 font-medium">Folder Path &amp; Role</th>
                <th className="py-2.5 px-3 font-medium">Parsed Artist / Album</th>
                <th className="py-2.5 px-3 font-medium">Catalog / Year</th>
                <th className="py-2.5 px-3 text-right font-medium">Tracks</th>
                <th className="py-2.5 pl-3 pr-4 text-right font-medium">Cohesion</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {items.map((folder) => {
                const children = childrenByParent.get(folder.rel_path) ?? [];
                const canExpand =
                  children.length > 0 || folder.cohesion_notes.length > 0;
                const isExpanded = expandedPaths.has(folder.rel_path);
                const cohesion = formatCohesionLabel(folder.cohesion_status);

                return (
                  <tr
                    key={folder.rel_path}
                    className="align-top hover:bg-surface/60 transition-colors"
                  >
                    <td className="py-2.5 pl-4 pr-3 min-w-[240px]">
                      <div className="flex items-start gap-2">
                        {canExpand ? (
                          <button
                            type="button"
                            onClick={() => toggleExpand(folder.rel_path)}
                            aria-expanded={isExpanded}
                            aria-label={`Toggle details for ${folder.rel_path}`}
                            className="mt-0.5 text-muted-foreground hover:text-foreground cursor-pointer shrink-0"
                          >
                            {isExpanded ? (
                              <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                            ) : (
                              <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                            )}
                          </button>
                        ) : (
                          <span className="inline-block w-3.5 shrink-0" aria-hidden="true" />
                        )}

                        <div className="min-w-0 space-y-0.5">
                          <div className="font-mono text-[12px] text-foreground break-all">
                            {folder.rel_path}
                          </div>
                          <div className="text-[12px] text-muted-foreground">
                            <span>{ROLE_LABELS[folder.role]}</span>
                            {folder.disc_no !== null && (
                              <>
                                <span aria-hidden="true"> · </span>
                                <span className="font-mono tabular-nums">
                                  Disc {folder.disc_no}
                                </span>
                              </>
                            )}
                            {folder.disc_count > 0 && (
                              <>
                                <span aria-hidden="true"> · </span>
                                <span className="font-mono tabular-nums">
                                  {folder.disc_count} disc{folder.disc_count === 1 ? '' : 's'}
                                </span>
                              </>
                            )}
                            {folder.appledouble_count > 0 && (
                              <>
                                <span aria-hidden="true"> · </span>
                                <span className="font-mono tabular-nums">
                                  {folder.appledouble_count} ._* skipped
                                </span>
                              </>
                            )}
                          </div>

                          {isExpanded && (
                            <div className="pt-2 space-y-1.5 text-[12px]">
                              {folder.cohesion_notes.length > 0 && (
                                <ul className="space-y-0.5 text-warning">
                                  {folder.cohesion_notes.map((note, idx) => (
                                    <li key={idx}>• {note}</li>
                                  ))}
                                </ul>
                              )}
                              {children.length > 0 && (
                                <div className="border-t border-border pt-1.5 space-y-1">
                                  {children.map((ch) => (
                                    <div
                                      key={ch.rel_path}
                                      className="flex items-center justify-between gap-3 text-muted-foreground"
                                    >
                                      <span className="font-mono truncate">
                                        {ch.folder_name}
                                        {ch.disc_no !== null ? ` (Disc ${ch.disc_no})` : ''}
                                      </span>
                                      <span className="font-mono tabular-nums shrink-0">
                                        {ROLE_LABELS[ch.role]} · {ch.total_track_count} tracks
                                      </span>
                                    </div>
                                  ))}
                                </div>
                              )}
                            </div>
                          )}
                        </div>
                      </div>
                    </td>

                    <td className="py-2.5 px-3 min-w-[200px]">
                      {folder.parsed_artist || folder.parsed_album ? (
                        <div className="space-y-0.5">
                          <div className="text-foreground font-medium">
                            {folder.parsed_album ?? folder.parsed_artist}
                          </div>
                          {folder.parsed_album && folder.parsed_artist && (
                            <div className="text-[12px] text-muted-foreground">
                              {folder.parsed_artist}
                            </div>
                          )}
                        </div>
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </td>

                    <td className="py-2.5 px-3 font-mono text-[12px] tabular-nums text-foreground-secondary whitespace-nowrap">
                      {[folder.catalog_id, folder.parsed_year?.toString()]
                        .filter(Boolean)
                        .join(' · ') || '—'}
                    </td>

                    <td className="py-2.5 px-3 text-right font-mono text-[12px] tabular-nums text-foreground whitespace-nowrap">
                      {folder.total_track_count.toLocaleString()}
                    </td>

                    <td className="py-2.5 pl-3 pr-4 text-right whitespace-nowrap">
                      <span className={cn('text-[12px] font-medium', cohesion.toneClass)}>
                        {cohesion.label}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
