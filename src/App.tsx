import {useCallback, useEffect, useState} from 'react';
import {Layout} from './components/Layout';
import {SyncStatusBar} from './components/SyncStatusBar';
import {TopBar, type AppSection, type MusicView} from './components/TopBar';
import {useTheme} from './hooks/use-theme';
import {
  fetchAuditAlbums,
  fetchAuditArtists,
  fetchAuditSummary,
  fetchMusicFolders,
  fetchProposals,
  fetchScanStatus,
  fetchSystemInfo,
  triggerMusicSovereigntyScan,
  triggerScan,
  type AlbumBlock,
  type ArtistChannel,
  type AuditSummary,
  type FilterType,
  type FolderRoleFilter,
  type MusicFoldersResponse,
  type MusicScanResponse,
  type ProposalCounts,
  type ScanRunStatus,
  type SystemInfoResponse,
} from './lib/api';
import {cn} from './lib/utils';
import {Aliases} from './pages/Aliases';
import {AuditOverview, type AuditSubView} from './pages/AuditOverview';
import {ExecuteBatch} from './pages/ExecuteBatch';
import {FoldersExplorer} from './pages/FoldersExplorer';
import {History} from './pages/History';
import {TriageQueue} from './pages/TriageQueue';
import {VideoHubOverview} from './pages/VideoHubOverview';

export default function App() {
  const {mode, resolvedTheme, setMode} = useTheme();

  // Top-level functional separation: Music vs. Movies & TV
  const [activeSection, setActiveSection] = useState<AppSection>('music');
  const [musicView, setMusicView] = useState<MusicView>('folders');
  const [auditSubView, setAuditSubView] = useState<AuditSubView>('anomalies');
  const [activeFilter, setActiveFilter] = useState<FilterType>('all');
  const [searchQuery, setSearchQuery] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');

  // Pass 1: System Info & Music Folder Sovereignty state
  const [systemInfo, setSystemInfo] = useState<SystemInfoResponse | null>(null);
  const [systemLoading, setSystemLoading] = useState(true);
  const [systemRefreshing, setSystemRefreshing] = useState(false);

  const [folderRoleFilter, setFolderRoleFilter] = useState<FolderRoleFilter>('ALL');
  const [folderSearch, setFolderSearch] = useState('');
  const [debouncedFolderSearch, setDebouncedFolderSearch] = useState('');
  const [foldersResponse, setFoldersResponse] = useState<MusicFoldersResponse | null>(null);
  const [lastMusicScan, setLastMusicScan] = useState<MusicScanResponse | null>(null);
  const [foldersLoading, setFoldersLoading] = useState(true);
  const [musicScanning, setMusicScanning] = useState(false);

  // Music Audit / Triage / Apply state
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

  // Debounce live search inputs
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedQuery(searchQuery);
    }, 150);
    return () => window.clearTimeout(timer);
  }, [searchQuery]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedFolderSearch(folderSearch);
    }, 150);
    return () => window.clearTimeout(timer);
  }, [folderSearch]);

  const loadSystemInfo = useCallback(async (isManual = false) => {
    if (isManual) setSystemRefreshing(true);
    else setSystemLoading(true);
    try {
      const info = await fetchSystemInfo();
      setSystemInfo(info);
    } catch {
      // Keep last known system info; error banner handled by primary boot
    } finally {
      setSystemLoading(false);
      setSystemRefreshing(false);
    }
  }, []);

  const loadFolders = useCallback(
    async (role: FolderRoleFilter, query: string) => {
      setFoldersLoading(true);
      try {
        const res = await fetchMusicFolders(role, query);
        setFoldersResponse(res);
      } catch (err) {
        setErrorMessage(
          err instanceof Error
            ? err.message
            : 'Unable to load music folder sovereignty tree',
        );
      } finally {
        setFoldersLoading(false);
      }
    },
    [],
  );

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
        await Promise.all([
          loadSystemInfo(false),
          loadSummaryAndStatus(),
          loadFolders('ALL', ''),
        ]);
        if (!cancelled) {
          await loadCollections('all', '');
        }
      } catch (err) {
        if (!cancelled) {
          setErrorMessage(
            err instanceof Error
              ? err.message
              : 'Unable to reach Media Medic API',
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
  }, [loadSystemInfo, loadSummaryAndStatus, loadFolders, loadCollections]);

  // Refetch Audit collections whenever filter or search changes
  useEffect(() => {
    if (loadingInitial) return;
    void loadCollections(activeFilter, debouncedQuery);
  }, [activeFilter, debouncedQuery, loadingInitial, loadCollections]);

  // Refetch Folder Sovereignty list whenever role filter or search changes
  useEffect(() => {
    if (loadingInitial) return;
    void loadFolders(folderRoleFilter, debouncedFolderSearch);
  }, [folderRoleFilter, debouncedFolderSearch, loadingInitial, loadFolders]);

  // Poll legacy audit scan status while a background scan is running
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

  const handleTriggerMusicScan = useCallback(async () => {
    setMusicScanning(true);
    try {
      setErrorMessage(null);
      const [sovereigntyRes, legacyStarted] = await Promise.all([
        triggerMusicSovereigntyScan(),
        triggerScan().catch(() => null),
      ]);
      setLastMusicScan(sovereigntyRes);
      if (legacyStarted) {
        setScanStatus(legacyStarted);
      }
      await Promise.all([
        loadFolders(folderRoleFilter, debouncedFolderSearch),
        loadSystemInfo(false),
        loadSummaryAndStatus(),
      ]);
      if (!legacyStarted || legacyStarted.status !== 'running') {
        await loadCollections(activeFilter, debouncedQuery);
      }
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : 'Failed to trigger music scan',
      );
    } finally {
      setMusicScanning(false);
    }
  }, [
    folderRoleFilter,
    debouncedFolderSearch,
    activeFilter,
    debouncedQuery,
    loadFolders,
    loadSystemInfo,
    loadSummaryAndStatus,
    loadCollections,
  ]);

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

  const musicNavItems: Array<{id: MusicView; label: string; count?: number}> = [
    {id: 'folders', label: 'Folders'},
    {id: 'audit', label: 'Audit'},
    {id: 'triage', label: 'Triage', count: pendingProposalsCount},
    {id: 'apply', label: 'Apply', count: readyToApplyCount},
    {id: 'history', label: 'History'},
    {id: 'aliases', label: 'Aliases'},
  ];

  return (
    <Layout
      header={
        <>
          <TopBar
            activeSection={activeSection}
            onSectionChange={setActiveSection}
            themeMode={mode}
            resolvedTheme={resolvedTheme}
            onThemeChange={setMode}
            scanStatus={scanStatus}
            musicScanning={musicScanning}
            systemRefreshing={systemRefreshing}
            onTriggerMusicScan={() => void handleTriggerMusicScan()}
            onRefreshSystemInfo={() => void loadSystemInfo(true)}
          />

          {/* Dedicated Music sub-navigation rail — rendered strictly inside the Music section */}
          {activeSection === 'music' && (
            <div className="border-b border-border-side bg-surface/60">
              <nav
                aria-label="Music workspace views"
                className="archival-rail flex items-center gap-5 overflow-x-auto py-2"
              >
                {musicNavItems.map((item) => {
                  const active = musicView === item.id;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => setMusicView(item.id)}
                      aria-current={active ? 'page' : undefined}
                      className={cn(
                        'archival-tab-transition inline-flex items-baseline gap-1.5 py-0.5 text-[12px] whitespace-nowrap shrink-0 border-b cursor-pointer',
                        active
                          ? 'border-foreground font-medium text-foreground'
                          : 'border-transparent text-muted-foreground hover:text-foreground',
                      )}
                    >
                      <span>{item.label}</span>
                      {typeof item.count === 'number' && item.count > 0 && (
                        <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
                          {item.count}
                        </span>
                      )}
                    </button>
                  );
                })}
              </nav>
            </div>
          )}
        </>
      }
      footer={
        activeSection === 'music' ? (
          <SyncStatusBar syncVersion={syncVersion} />
        ) : undefined
      }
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
              void loadSystemInfo(true);
              void loadSummaryAndStatus();
              void loadFolders(folderRoleFilter, debouncedFolderSearch);
              void loadCollections(activeFilter, debouncedQuery);
            }}
            className="border border-danger-border px-3 py-1 text-[12px] font-medium hover:bg-background cursor-pointer"
          >
            Retry
          </button>
        </div>
      )}

      {activeSection === 'video' ? (
        <VideoHubOverview
          systemInfo={systemInfo}
          loading={systemLoading}
          refreshing={systemRefreshing}
          onRefresh={() => void loadSystemInfo(true)}
        />
      ) : musicView === 'folders' ? (
        <FoldersExplorer
          systemInfo={systemInfo}
          foldersResponse={foldersResponse}
          lastScan={lastMusicScan}
          roleFilter={folderRoleFilter}
          onRoleFilterChange={setFolderRoleFilter}
          searchQuery={folderSearch}
          onSearchChange={setFolderSearch}
          loading={foldersLoading}
          scanning={musicScanning}
          onTriggerScan={() => void handleTriggerMusicScan()}
        />
      ) : musicView === 'triage' ? (
        <TriageQueue
          summary={summary}
          onTriggerScan={() => void handleTriggerMusicScan()}
          onCountsChange={handleProposalCountsChange}
        />
      ) : musicView === 'apply' ? (
        <ExecuteBatch
          onNavigateTriage={() => setMusicView('triage')}
          onNavigateHistory={() => setMusicView('history')}
          onBatchComplete={handleBatchMutation}
        />
      ) : musicView === 'history' ? (
        <History
          onNavigateApply={() => setMusicView('apply')}
          onRollbackComplete={handleBatchMutation}
        />
      ) : musicView === 'aliases' ? (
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
          onTriggerScan={() => void handleTriggerMusicScan()}
        />
      )}
    </Layout>
  );
}
