import {useCallback, useEffect, useState} from 'react';
import {Layout} from './components/Layout';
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
import {Aliases} from './pages/Aliases';
import {AuditOverview, type AuditSubView} from './pages/AuditOverview';
import {ExecuteBatch} from './pages/ExecuteBatch';
import {History} from './pages/History';
import {TriageQueue} from './pages/TriageQueue';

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

  return (
    <Layout
      header={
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
      }
      footer={<SyncStatusBar syncVersion={syncVersion} />}
    >
      {errorMessage && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 border border-danger-border bg-danger-surface px-4 py-2.5 text-[13px] text-danger"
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
        <AuditOverview
          summary={summary}
          scanStatus={scanStatus}
          artists={artists}
          albums={albums}
          auditSubView={auditSubView}
          onSubViewChange={setAuditSubView}
          activeFilter={activeFilter}
          onFilterChange={setActiveFilter}
          searchQuery={searchQuery}
          debouncedQuery={debouncedQuery}
          onSearchChange={setSearchQuery}
          loadingInitial={loadingInitial}
          loadingList={loadingList}
          expandedChannels={expandedChannels}
          expandedAlbums={expandedAlbums}
          onToggleChannel={toggleChannel}
          onToggleAlbum={toggleAlbum}
          onTriggerScan={() => void handleTriggerScan()}
        />
      )}
    </Layout>
  );
}
