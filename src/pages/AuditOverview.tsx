import {AlbumBlockCard} from '../components/AlbumBlockCard';
import {ArtistChannelCard} from '../components/ArtistChannelCard';
import {EmptyArchiveState} from '../components/EmptyArchiveState';
import {FilterToolbar} from '../components/FilterToolbar';
import {SummaryStrip} from '../components/SummaryStrip';
import type {
  AlbumBlock,
  ArtistChannel,
  AuditSummary,
  FilterType,
  ScanRunStatus,
} from '../lib/api';
import {cn} from '../lib/utils';
import {DiscNormalizerView} from './DiscNormalizerView';
import {MusicAnomalyAuditor} from './MusicAnomalyAuditor';

export type AuditSubView = 'anomalies' | 'discs' | 'channels' | 'blocks';

interface AuditOverviewProps {
  summary: AuditSummary | null;
  scanStatus: ScanRunStatus | null;
  artists: ArtistChannel[];
  albums: AlbumBlock[];
  auditSubView: AuditSubView;
  onSubViewChange: (subView: AuditSubView) => void;
  activeFilter: FilterType;
  onFilterChange: (filter: FilterType) => void;
  searchQuery: string;
  debouncedQuery: string;
  onSearchChange: (query: string) => void;
  loadingInitial: boolean;
  loadingList: boolean;
  expandedChannels: ReadonlySet<string>;
  expandedAlbums: ReadonlySet<string>;
  onToggleChannel: (artistKey: string) => void;
  onToggleAlbum: (albumKey: string) => void;
  onTriggerScan: () => void;
}

const AUDIT_TABS: Array<{id: AuditSubView; label: string}> = [
  {id: 'anomalies', label: 'Anomaly Auditor'},
  {id: 'discs', label: 'Disc Normalizer'},
  {id: 'channels', label: 'Artist Channels'},
  {id: 'blocks', label: 'Album Blocks'},
];

export function AuditOverview({
  summary,
  scanStatus,
  artists,
  albums,
  auditSubView,
  onSubViewChange,
  activeFilter,
  onFilterChange,
  searchQuery,
  debouncedQuery,
  onSearchChange,
  loadingInitial,
  loadingList,
  expandedChannels,
  expandedAlbums,
  onToggleChannel,
  onToggleAlbum,
  onTriggerScan,
}: AuditOverviewProps) {
  const hasLibraryData = (summary?.total_tracks ?? 0) > 0;
  const visibleCount =
    auditSubView === 'channels' ? artists.length : albums.length;
  const entityLabel =
    auditSubView === 'channels'
      ? visibleCount === 1
        ? 'channel'
        : 'channels'
      : visibleCount === 1
        ? 'block'
        : 'blocks';

  return (
    <div className="space-y-6">
      {/* Unified Audit Sub-View Rail */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border-side pb-3">
        <div
          role="tablist"
          aria-label="Music audit views"
          className="inline-flex flex-wrap items-center border border-border-side bg-surface p-0.5 gap-0.5"
        >
          {AUDIT_TABS.map((tab) => {
            const active = auditSubView === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => onSubViewChange(tab.id)}
                className={cn(
                  'archival-tab-transition px-3 py-1.5 text-[13px] font-medium whitespace-nowrap shrink-0 cursor-pointer',
                  active
                    ? 'bg-background text-foreground'
                    : 'text-muted-foreground hover:text-foreground',
                )}
              >
                {tab.label}
              </button>
            );
          })}
        </div>

        {(auditSubView === 'channels' || auditSubView === 'blocks') && (
          <span className="font-mono text-[12px] tabular-nums text-muted-foreground">
            {visibleCount.toLocaleString()} {entityLabel}
          </span>
        )}
      </div>

      {auditSubView === 'anomalies' ? (
        <MusicAnomalyAuditor onTriggerScan={onTriggerScan} />
      ) : auditSubView === 'discs' ? (
        <DiscNormalizerView onTriggerScan={onTriggerScan} />
      ) : (
        <>
          <SummaryStrip
            summary={summary}
            scanStatus={scanStatus}
            activeFilter={activeFilter}
            onSelectFilter={(nextFilter) => {
              onFilterChange(nextFilter);
              if (
                nextFilter === 'split_album' ||
                nextFilter === 'missing_album_artist'
              ) {
                onSubViewChange('blocks');
              } else if (nextFilter === 'artist_duplicate') {
                onSubViewChange('channels');
              }
            }}
            loading={loadingInitial}
          />

          {!loadingInitial && !hasLibraryData ? (
            <EmptyArchiveState
              summary={summary}
              scanStatus={scanStatus}
              onTriggerScan={onTriggerScan}
            />
          ) : (
            <section aria-label="Audit archive workspace" className="space-y-4">
              <FilterToolbar
                activeFilter={activeFilter}
                onFilterChange={onFilterChange}
                searchQuery={searchQuery}
                onSearchChange={onSearchChange}
                summary={summary}
                visibleCount={visibleCount}
                entityLabel={entityLabel}
              />

              {loadingInitial || loadingList ? (
                <div className="space-y-2.5" aria-busy="true">
                  {Array.from({length: 4}).map((_, idx) => (
                    <div
                      key={idx}
                      className="archival-card h-[76px] bg-surface"
                    />
                  ))}
                </div>
              ) : auditSubView === 'channels' ? (
                artists.length === 0 ? (
                  <div className="archival-card bg-surface px-6 py-10 text-center space-y-3">
                    <p className="text-[14px] text-foreground">
                      No artist channels match the current filter.
                    </p>
                    <button
                      type="button"
                      onClick={() => {
                        onFilterChange('all');
                        onSearchChange('');
                      }}
                      className="border border-border-side bg-background px-3.5 py-1.5 text-[12px] text-foreground hover:border-border-strong cursor-pointer"
                    >
                      Reset filters
                    </button>
                  </div>
                ) : (
                  <div
                    key={`channels-${activeFilter}-${debouncedQuery}`}
                    className="space-y-2.5"
                  >
                    {artists.map((channel, index) => (
                      <ArtistChannelCard
                        key={channel.artist_key}
                        channel={channel}
                        staggerIndex={index < 8 ? index : undefined}
                        expanded={expandedChannels.has(channel.artist_key)}
                        onToggleChannel={() => onToggleChannel(channel.artist_key)}
                        expandedAlbums={expandedAlbums}
                        onToggleAlbum={onToggleAlbum}
                      />
                    ))}
                  </div>
                )
              ) : albums.length === 0 ? (
                <div className="archival-card bg-surface px-6 py-10 text-center space-y-3">
                  <p className="text-[14px] text-foreground">
                    No album blocks match the current filter.
                  </p>
                  <button
                    type="button"
                    onClick={() => {
                      onFilterChange('all');
                      onSearchChange('');
                    }}
                    className="border border-border-side bg-background px-3.5 py-1.5 text-[12px] text-foreground hover:border-border-strong cursor-pointer"
                  >
                    Reset filters
                  </button>
                </div>
              ) : (
                <div
                  key={`blocks-${activeFilter}-${debouncedQuery}`}
                  className="grid grid-cols-1 gap-2.5 lg:grid-cols-2 items-start"
                >
                  {albums.map((block, index) => (
                    <div
                      key={block.album_key}
                      className={
                        expandedAlbums.has(block.album_key)
                          ? 'lg:col-span-2'
                          : undefined
                      }
                    >
                      <AlbumBlockCard
                        block={block}
                        staggerIndex={index < 8 ? index : undefined}
                        expanded={expandedAlbums.has(block.album_key)}
                        onToggle={() => onToggleAlbum(block.album_key)}
                      />
                    </div>
                  ))}
                </div>
              )}
            </section>
          )}
        </>
      )}
    </div>
  );
}

