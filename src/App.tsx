import {MotionConfig, motion} from 'motion/react';
import {useCallback, useEffect, useState} from 'react';
import {AlbumBlockCard} from './components/AlbumBlockCard';
import {ArtistChannelCard} from './components/ArtistChannelCard';
import {EmptyArchiveState} from './components/EmptyArchiveState';
import {FilterToolbar} from './components/FilterToolbar';
import {SummaryStrip} from './components/SummaryStrip';
import {SyncStatusBar} from './components/SyncStatusBar';
import {TopBar, type ArchiveView} from './components/TopBar';
import {useTheme} from './hooks/use-theme';
import {
  fetchAuditAlbums,
  fetchAuditArtists,
  fetchAuditSummary,
  fetchProposals,
  fetchScanStatus,
  triggerScan,
  type AlbumBlock,
  type ArtistChannel,
  type AuditSummary,
  type FilterType,
  type ProposalCounts,
  type ScanRunStatus,
} from './lib/api';
import {fadeVariants} from './lib/motion';
import {cn} from './lib/utils';
import {Aliases} from './pages/Aliases';
import {ExecuteBatch} from './pages/ExecuteBatch';
import {History} from './pages/History';
import {TriageQueue} from './pages/TriageQueue';

type AuditSubView = 'channels' | 'blocks';

export default function App() {
  const {mode, resolvedTheme, setMode} = useTheme();

  const [activeView, setActiveView] = useState<ArchiveView>('audit');
  const [auditSubView, setAuditSubView] = useState<AuditSubView>('channels');
  const [activeFilter, setActiveFilter] = useState<FilterType>('all');
  const [searchQuery, setSearchQuery] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');

  const [summary, setSummary] = useState<AuditSummary | null>(null);
  const [scanStatus, setScanStatus] = useState<ScanRunStatus | null>(null);
  const [artists, setArtists] = useState<ArtistChannel[]>([]);
  const [albums, setAlbums] = useState<AlbumBlock[]>([]);
  const [pendingProposalsCount, setPendingProposalsCount] = useState(0);
  const [readyToApplyCount, setReadyToApplyCount] = useState(0);
  const [syncVersion, setSyncVersion] = useState(0);

  const [loadingInitial, setLoadingInitial] = useState(true);
  const [loadingList, setLoadingList] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const [expandedChannels, setExpandedChannels] = useState<Set<string>>(
    () => new Set(),
  );
  const [expandedAlbums, setExpandedAlbums] = useState<Set<string>>(
    () => new Set(),
  );

  // Debounce live search input
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedQuery(searchQuery);
    }, 150);
    return () => window.clearTimeout(timer);
  }, [searchQuery]);

  const loadSummaryAndStatus = useCallback(async () => {
    const [summaryRes, statusRes, proposalsRes] = await Promise.all([
      fetchAuditSummary(),
      fetchScanStatus(),
      fetchProposals('pending', 'all', '').catch(() => null),
    ]);
    setSummary(summaryRes);
    setScanStatus(statusRes);
    if (proposalsRes) {
      setPendingProposalsCount(proposalsRes.counts.pending);
      setReadyToApplyCount(
        proposalsRes.counts.approved + proposalsRes.counts.edited,
      );
    }
  }, []);

  const loadCollections = useCallback(
    async (filter: FilterType, query: string) => {
      setLoadingList(true);
      try {
        const [artistsRes, albumsRes] = await Promise.all([
          fetchAuditArtists(filter, query),
          fetchAuditAlbums(filter, query),
        ]);
        setArtists(artistsRes.items);
        setAlbums(albumsRes.items);
        setErrorMessage(null);
      } catch (err) {
        setErrorMessage(
          err instanceof Error
            ? err.message
            : 'Unable to load library audit data',
        );
      } finally {
        setLoadingList(false);
      }
    },
    [],
  );

  // Initial load
  useEffect(() => {
    let cancelled = false;
    async function boot() {
      setLoadingInitial(true);
      try {
        await loadSummaryAndStatus();
        if (!cancelled) {
          await loadCollections('all', '');
        }
      } catch (err) {
        if (!cancelled) {
          setErrorMessage(
            err instanceof Error
              ? err.message
              : 'Unable to reach music-curator API',
          );
        }
      } finally {
        if (!cancelled) setLoadingInitial(false);
      }
    }
    void boot();
    return () => {
      cancelled = true;
    };
  }, [loadSummaryAndStatus, loadCollections]);

  // Refetch collections whenever filter or search changes
  useEffect(() => {
    if (loadingInitial) return;
    void loadCollections(activeFilter, debouncedQuery);
  }, [activeFilter, debouncedQuery, loadingInitial, loadCollections]);

  // Poll scan status while a background scan is running
  useEffect(() => {
    if (scanStatus?.status !== 'running') return undefined;
    const interval = window.setInterval(() => {
      void (async () => {
        try {
          const next = await fetchScanStatus();
          setScanStatus(next);
          if (next.status !== 'running') {
            await loadSummaryAndStatus();
            await loadCollections(activeFilter, debouncedQuery);
          }
        } catch {
          // Keep last known status; next poll will retry
        }
      })();
    }, 1000);
    return () => window.clearInterval(interval);
  }, [
    scanStatus?.status,
    activeFilter,
    debouncedQuery,
    loadSummaryAndStatus,
    loadCollections,
  ]);

  const handleTriggerScan = useCallback(async () => {
    try {
      setErrorMessage(null);
      const started = await triggerScan();
      setScanStatus(started);
      if (started.status !== 'running') {
        await loadSummaryAndStatus();
        await loadCollections(activeFilter, debouncedQuery);
      }
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : 'Failed to trigger library scan',
      );
    }
  }, [activeFilter, debouncedQuery, loadSummaryAndStatus, loadCollections]);

  const handleProposalCountsChange = useCallback((counts: ProposalCounts) => {
    setPendingProposalsCount(counts.pending);
    setReadyToApplyCount(counts.approved + counts.edited);
  }, []);

  const handleBatchMutation = useCallback(() => {
    setSyncVersion((v) => v + 1);
    void loadSummaryAndStatus();
    void loadCollections(activeFilter, debouncedQuery);
  }, [activeFilter, debouncedQuery, loadSummaryAndStatus, loadCollections]);

  const toggleChannel = useCallback((artistKey: string) => {
    setExpandedChannels((prev) => {
      const next = new Set(prev);
      if (next.has(artistKey)) next.delete(artistKey);
      else next.add(artistKey);
      return next;
    });
  }, []);

  const toggleAlbum = useCallback((albumKey: string) => {
    setExpandedAlbums((prev) => {
      const next = new Set(prev);
      if (next.has(albumKey)) next.delete(albumKey);
      else next.add(albumKey);
      return next;
    });
  }, []);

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
    <MotionConfig reducedMotion="user">
      <div
        id="top"
        className="flex min-h-screen flex-col bg-background text-foreground"
      >
        <TopBar
          activeView={activeView}
          onViewChange={setActiveView}
          pendingProposalsCount={pendingProposalsCount}
          readyToApplyCount={readyToApplyCount}
          mountMode={summary?.mode ?? 'read-only'}
          themeMode={mode}
          resolvedTheme={resolvedTheme}
          onThemeChange={setMode}
          scanStatus={scanStatus}
          onTriggerScan={() => void handleTriggerScan()}
        />

        <main className="mx-auto w-full max-w-[1360px] flex-1 px-6 py-8 sm:px-8 space-y-8">
          {errorMessage && (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-3 border border-danger-border bg-danger-surface px-4 py-3 text-[13px] text-danger"
            >
              <span>{errorMessage}</span>
              <button
                type="button"
                onClick={() => {
                  setErrorMessage(null);
                  void loadSummaryAndStatus();
                  void loadCollections(activeFilter, debouncedQuery);
                }}
                className="border border-danger-border px-3 py-1 text-[12px] font-medium hover:bg-background cursor-pointer"
              >
                Retry
              </button>
            </div>
          )}

          {activeView === 'triage' ? (
            <TriageQueue
              summary={summary}
              onTriggerScan={() => void handleTriggerScan()}
              onCountsChange={handleProposalCountsChange}
            />
          ) : activeView === 'apply' ? (
            <ExecuteBatch
              onNavigateTriage={() => setActiveView('triage')}
              onNavigateHistory={() => setActiveView('history')}
              onBatchComplete={handleBatchMutation}
            />
          ) : activeView === 'history' ? (
            <History
              onNavigateApply={() => setActiveView('apply')}
              onRollbackComplete={handleBatchMutation}
            />
          ) : activeView === 'aliases' ? (
            <Aliases />
          ) : (
            <>
              <SummaryStrip
                summary={summary}
                scanStatus={scanStatus}
                activeFilter={activeFilter}
                onSelectFilter={(nextFilter) => {
                  setActiveFilter(nextFilter);
                  if (
                    nextFilter === 'split_album' ||
                    nextFilter === 'missing_album_artist'
                  ) {
                    setAuditSubView('blocks');
                  } else if (nextFilter === 'artist_duplicate') {
                    setAuditSubView('channels');
                  }
                }}
                loading={loadingInitial}
              />

              {!loadingInitial && !hasLibraryData ? (
                <EmptyArchiveState
                  summary={summary}
                  scanStatus={scanStatus}
                  onTriggerScan={() => void handleTriggerScan()}
                />
              ) : (
                <section
                  aria-label="Audit archive workspace"
                  className="space-y-6"
                >
                  {/* Audit View Switcher: Artist Channels vs Album Blocks */}
                  <div className="flex flex-wrap items-center justify-between gap-4 border-b border-border pb-4">
                    <div
                      role="tablist"
                      aria-label="Audit archive layout"
                      className="inline-flex items-center border border-border bg-surface p-0.5"
                    >
                      <button
                        type="button"
                        role="tab"
                        aria-selected={auditSubView === 'channels'}
                        onClick={() => setAuditSubView('channels')}
                        className={cn(
                          'px-3.5 py-1.5 text-[12px] font-medium transition-colors whitespace-nowrap cursor-pointer',
                          auditSubView === 'channels'
                            ? 'bg-background text-foreground'
                            : 'text-muted-foreground hover:text-foreground',
                        )}
                      >
                        Artist Channels
                      </button>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={auditSubView === 'blocks'}
                        onClick={() => setAuditSubView('blocks')}
                        className={cn(
                          'px-3.5 py-1.5 text-[12px] font-medium transition-colors whitespace-nowrap cursor-pointer',
                          auditSubView === 'blocks'
                            ? 'bg-background text-foreground'
                            : 'text-muted-foreground hover:text-foreground',
                        )}
                      >
                        Album Blocks
                      </button>
                    </div>

                    <span className="font-mono text-[12px] tabular-nums text-muted-foreground">
                      {visibleCount} {entityLabel}
                    </span>
                  </div>

                  <FilterToolbar
                    activeFilter={activeFilter}
                    onFilterChange={setActiveFilter}
                    searchQuery={searchQuery}
                    onSearchChange={setSearchQuery}
                    summary={summary}
                    visibleCount={visibleCount}
                    entityLabel={entityLabel}
                  />

                  {loadingInitial || loadingList ? (
                    <div className="space-y-3" aria-busy="true">
                      {Array.from({length: 4}).map((_, idx) => (
                        <div
                          key={idx}
                          className="h-[88px] border border-border bg-surface"
                        />
                      ))}
                    </div>
                  ) : auditSubView === 'channels' ? (
                    artists.length === 0 ? (
                      <div className="border border-border bg-surface px-6 py-10 text-center space-y-3">
                        <p className="text-[14px] text-foreground">
                          No artist channels match the current filter.
                        </p>
                        <button
                          type="button"
                          onClick={() => {
                            setActiveFilter('all');
                            setSearchQuery('');
                          }}
                          className="border border-border bg-background px-3.5 py-1.5 text-[12px] text-foreground hover:border-border-strong cursor-pointer"
                        >
                          Reset filters
                        </button>
                      </div>
                    ) : (
                      <motion.div
                        key={`channels-${activeFilter}-${debouncedQuery}`}
                        variants={fadeVariants}
                        initial="initial"
                        animate="animate"
                        className="space-y-3"
                      >
                        {artists.map((channel) => (
                          <ArtistChannelCard
                            key={channel.artist_key}
                            channel={channel}
                            expanded={expandedChannels.has(channel.artist_key)}
                            onToggleChannel={() =>
                              toggleChannel(channel.artist_key)
                            }
                            expandedAlbums={expandedAlbums}
                            onToggleAlbum={toggleAlbum}
                          />
                        ))}
                      </motion.div>
                    )
                  ) : albums.length === 0 ? (
                    <div className="border border-border bg-surface px-6 py-10 text-center space-y-3">
                      <p className="text-[14px] text-foreground">
                        No album blocks match the current filter.
                      </p>
                      <button
                        type="button"
                        onClick={() => {
                          setActiveFilter('all');
                          setSearchQuery('');
                        }}
                        className="border border-border bg-background px-3.5 py-1.5 text-[12px] text-foreground hover:border-border-strong cursor-pointer"
                      >
                        Reset filters
                      </button>
                    </div>
                  ) : (
                    <motion.div
                      key={`blocks-${activeFilter}-${debouncedQuery}`}
                      variants={fadeVariants}
                      initial="initial"
                      animate="animate"
                      className="grid grid-cols-1 gap-3 lg:grid-cols-2 items-start"
                    >
                      {albums.map((block) => (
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
                            expanded={expandedAlbums.has(block.album_key)}
                            onToggle={() => toggleAlbum(block.album_key)}
                          />
                        </div>
                      ))}
                    </motion.div>
                  )}
                </section>
              )}
            </>
          )}
        </main>

        <SyncStatusBar syncVersion={syncVersion} />
      </div>
    </MotionConfig>
  );
}
