import {CheckCircle2, Info, X, XCircle} from 'lucide-react';
import {useCallback, useEffect, useRef, useState} from 'react';
import {AudioQuickFixFlyout} from './components/AudioQuickFixFlyout';
import {FluentSegmentedControl} from './components/FluentControls';
import {FluentNavShell, type HubSection} from './components/FluentNavShell';
import {
  GlobalDragOverlay,
  MediaDropzone,
  type ActiveUploadProgress,
} from './components/MediaDropzone';
import {TopBar} from './components/TopBar';
import {VideoPlanDrawer} from './components/VideoPlanDrawer';
import {useTheme} from './hooks/use-theme';
import {
  fetchAuditSummary,
  fetchIntakeItems,
  fetchMusicAuditFindings,
  fetchMusicFolders,
  fetchProposals,
  fetchRuntimeSettings,
  fetchSyncStatus,
  fetchSystemInfo,
  fetchVideoJobs,
  fetchVideoLibrary,
  fetchVideoPlan,
  inspectIntakePath,
  markControl4Scanned,
  runMusicAudit,
  scanVideoLibraries,
  syncArrLibraries,
  triggerJellyfinRefreshScope,
  triggerMusicSovereigntyScan,
  triggerScan,
  uploadIntakeFileWithProgress,
  type AuditSummary,
  type FolderRoleFilter,
  type IntakeInspectResponse,
  type IntakeItemRecord,
  type MusicFoldersResponse,
  type MusicScanResponse,
  type ProposalCounts,
  type RuntimeSettingsRecord,
  type SyncStatusResponse,
  type SystemInfoResponse,
  type VideoFileRecord,
} from './lib/api';
import {cn} from './lib/utils';
import {Aliases} from './pages/Aliases';
import {DiscNormalizerView} from './pages/DiscNormalizerView';
import {ExecuteBatch} from './pages/ExecuteBatch';
import {FoldersExplorer} from './pages/FoldersExplorer';
import {IntakeHub} from './pages/IntakeHub';
import {JobsAndRollback} from './pages/JobsAndRollback';
import {MusicAnomalyAuditor} from './pages/MusicAnomalyAuditor';
import {SettingsIntegrations} from './pages/SettingsIntegrations';
import {TriageQueue} from './pages/TriageQueue';
import {VideoHubOverview} from './pages/VideoHubOverview';
import {VideoQueueToast} from './components/VideoQueueToast';
import {C4RebuildToast} from './components/C4RebuildToast';
import {MusicBatchToast} from './components/MusicBatchToast';
import {ScanProgressToast} from './components/ScanProgressToast';

type MusicTabId = 'folders' | 'auditor' | 'discs' | 'triage' | 'apply' | 'aliases';

interface ToastState {
  id: number;
  message: string;
  tone: 'success' | 'danger' | 'info';
}

export default function App() {
  const {mode, toggleTheme} = useTheme();

  // Confirmed launch behavior: Always open directly on Intake & Hub
  const [activeSection, setActiveSection] = useState<HubSection>('intake');
  const [musicTab, setMusicTab] = useState<MusicTabId>('folders');

  // Global search / quick path input
  const [globalSearch, setGlobalSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [inspectingPath, setInspectingPath] = useState(false);

  // Core runtime & sync state
  const [systemInfo, setSystemInfo] = useState<SystemInfoResponse | null>(null);
  const [syncStatus, setSyncStatus] = useState<SyncStatusResponse | null>(null);
  const [runtimeSettings, setRuntimeSettings] = useState<RuntimeSettingsRecord | null>(null);
  const [summary, setSummary] = useState<AuditSummary | null>(null);

  // Music Folder Sovereignty & counts
  const [folderRoleFilter, setFolderRoleFilter] = useState<FolderRoleFilter>('ALL');
  const [folderSearch, setFolderSearch] = useState('');
  const [foldersResponse, setFoldersResponse] = useState<MusicFoldersResponse | null>(null);
  const [lastMusicScan, setLastMusicScan] = useState<MusicScanResponse | null>(null);
  const [foldersLoading, setFoldersLoading] = useState(true);
  const [pendingProposalsCount, setPendingProposalsCount] = useState(0);
  const [readyToApplyCount, setReadyToApplyCount] = useState(0);
  const [musicFindingsCount, setMusicFindingsCount] = useState(0);

  // Video & Jobs badge counts + refresh triggers
  const [videoNeedsActionCount, setVideoNeedsActionCount] = useState(0);
  const [activeJobsCount, setActiveJobsCount] = useState(0);
  const [videoRefreshToken, setVideoRefreshToken] = useState(0);

  // Intake items & multi-file batch queue flyout state
  const [intakeItems, setIntakeItems] = useState<IntakeItemRecord[]>([]);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<ActiveUploadProgress | null>(null);
  const [intakeBatch, setIntakeBatch] = useState<IntakeInspectResponse[]>([]);
  const [activeBatchIdx, setActiveBatchIdx] = useState(0);
  const [intakeFlyoutOpen, setIntakeFlyoutOpen] = useState(false);

  // Direct library video planner drawer (when clicking Plan / Remux in Movies & TV)
  const [libraryPlannerVideo, setLibraryPlannerVideo] = useState<VideoFileRecord | null>(null);

  // Busy flags for 1-click actions
  const [busyActions, setBusyActions] = useState<{
    videoScan?: boolean;
    musicScan?: boolean;
    arrSync?: boolean;
    musicAudit?: boolean;
    jellyfinRefresh?: boolean;
    control4Mark?: boolean;
  }>({});

  // Acrylic toast notifications
  const [toast, setToast] = useState<ToastState | null>(null);
  const toastTimerRef = useRef<number | null>(null);

  const notify = useCallback((message: string, tone: 'success' | 'danger' | 'info' = 'info') => {
    const id = Date.now();
    setToast({id, message, tone});
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => {
      setToast((curr) => (curr?.id === id ? null : curr));
    }, 4200);
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(globalSearch), 150);
    return () => window.clearTimeout(timer);
  }, [globalSearch]);

  const loadSystemAndSync = useCallback(async () => {
    const [info, sync, rt] = await Promise.all([
      fetchSystemInfo().catch(() => null),
      fetchSyncStatus().catch(() => null),
      fetchRuntimeSettings().catch(() => null),
    ]);
    if (info) setSystemInfo(info);
    if (sync) setSyncStatus(sync);
    if (rt) setRuntimeSettings(rt);
  }, []);

  useEffect(() => {
    const onC4Finished = () => {
      void loadSystemAndSync();
    };
    window.addEventListener('mm:c4-rebuild-finished', onC4Finished);
    return () => window.removeEventListener('mm:c4-rebuild-finished', onC4Finished);
  }, [loadSystemAndSync]);

  const loadBadgesAndCounts = useCallback(async () => {
    const [videoRes, jobsRes, auditRes, proposalsRes, intakeRes, sumRes] = await Promise.all([
      fetchVideoLibrary().catch(() => null),
      fetchVideoJobs().catch(() => null),
      fetchMusicAuditFindings({status: 'open', pageSize: 1}).catch(() => null),
      fetchProposals('pending', 'all', '').catch(() => null),
      fetchIntakeItems(25).catch(() => null),
      fetchAuditSummary().catch(() => null),
    ]);

    if (videoRes) {
      const remux = videoRes.counts.by_status.REMUX_AUDIO_ONLY || 0;
      const review = videoRes.counts.by_status.REVIEW_REQUIRED || 0;
      const transcode = videoRes.counts.by_status.VIDEO_TRANSCODE_NEEDED || 0;
      setVideoNeedsActionCount(remux + review + transcode);
    }
    if (jobsRes) {
      const active = (jobsRes.counts.queued || 0) + (jobsRes.counts.running || 0);
      setActiveJobsCount(active);
    }
    if (auditRes) {
      setMusicFindingsCount(auditRes.counts.by_status.open || 0);
    }
    if (proposalsRes) {
      setPendingProposalsCount(proposalsRes.counts.pending);
      setReadyToApplyCount(proposalsRes.counts.approved + proposalsRes.counts.edited);
    }
    if (intakeRes) {
      setIntakeItems(intakeRes.items);
    }
    if (sumRes) {
      setSummary(sumRes);
    }
  }, []);

  const loadFolders = useCallback(async (role: FolderRoleFilter, query: string) => {
    setFoldersLoading(true);
    try {
      const res = await fetchMusicFolders(role, query);
      setFoldersResponse(res);
    } catch {
      // handled gracefully by FoldersExplorer
    } finally {
      setFoldersLoading(false);
    }
  }, []);

  // Boot load
  useEffect(() => {
    void Promise.all([loadSystemAndSync(), loadBadgesAndCounts(), loadFolders('ALL', '')]);
  }, [loadSystemAndSync, loadBadgesAndCounts, loadFolders]);

  // Light background badge poll for active jobs (3s when not on Jobs tab)
  useEffect(() => {
    if (activeSection === 'jobs') return undefined;
    const timer = window.setInterval(() => {
      void fetchVideoJobs()
        .then((jobsRes) => {
          setActiveJobsCount((jobsRes.counts.queued || 0) + (jobsRes.counts.running || 0));
        })
        .catch(() => {});
    }, 3000);
    return () => window.clearInterval(timer);
  }, [activeSection]);

  // Refetch Music folders on filter/search
  useEffect(() => {
    const q = folderSearch || (debouncedSearch.startsWith('/') ? '' : debouncedSearch);
    void loadFolders(folderRoleFilter, q);
  }, [folderRoleFilter, folderSearch, debouncedSearch, loadFolders]);

  // Multi-file upload handler: streams files sequentially, opens flyout immediately with batch switcher
  const handleFilesSelected = useCallback(
    async (files: File[]) => {
      if (files.length === 0 || uploading) return;
      setUploading(true);
      const uploadedBatch: IntakeInspectResponse[] = [];
      let failedCount = 0;

      for (let i = 0; i < files.length; i += 1) {
        const file = files[i];
        setUploadProgress({
          filename: file.name,
          fileIndex: i + 1,
          totalFiles: files.length,
          percent: 0,
          mbps: 0,
        });
        try {
          const result = await uploadIntakeFileWithProgress(file, (prog) => {
            setUploadProgress({
              filename: file.name,
              fileIndex: i + 1,
              totalFiles: files.length,
              percent: prog.percent,
              mbps: prog.mbps,
            });
          });
          uploadedBatch.push(result);
        } catch (err) {
          failedCount += 1;
          notify(
            err instanceof Error ? err.message : `Failed to upload ${file.name}`,
            'danger',
          );
        }
      }

      setUploading(false);
      setUploadProgress(null);

      if (uploadedBatch.length > 0) {
        setLibraryPlannerVideo(null);
        setIntakeBatch(uploadedBatch);
        setActiveBatchIdx(0);
        setIntakeFlyoutOpen(true);
        setVideoRefreshToken((v) => v + 1);
        void loadBadgesAndCounts();
        notify(
          uploadedBatch.length === 1
            ? `Inspected ${uploadedBatch[0].intake.filename}`
            : `Inspected ${uploadedBatch.length} media files${failedCount ? ` (${failedCount} skipped)` : ''}`,
          'success',
        );
      }
    },
    [uploading, notify, loadBadgesAndCounts],
  );

  // Instant server path inspection (/media/... or /staging/...)
  const handleInspectServerPath = useCallback(
    async (serverPath: string) => {
      setInspectingPath(true);
      try {
        const res = await inspectIntakePath(serverPath);
        setLibraryPlannerVideo(null);
        setIntakeBatch([res]);
        setActiveBatchIdx(0);
        setIntakeFlyoutOpen(true);
        setVideoRefreshToken((v) => v + 1);
        void loadBadgesAndCounts();
        notify(`Inspected ${res.intake.filename}`, 'success');
      } catch (err) {
        notify(err instanceof Error ? err.message : 'Unable to inspect server path', 'danger');
      } finally {
        setInspectingPath(false);
      }
    },
    [notify, loadBadgesAndCounts],
  );

  // Open an existing intake item from the Recent Intake table
  const handleOpenIntakeItem = useCallback(
    async (item: IntakeItemRecord) => {
      if (item.kind === 'video' && item.video_file_id) {
        try {
          const plan = await fetchVideoPlan(item.video_file_id);
          setLibraryPlannerVideo(null);
          setIntakeBatch([
            {
              intake: item,
              kind: 'video',
              video: plan.video,
              plan,
            },
          ]);
          setActiveBatchIdx(0);
          setIntakeFlyoutOpen(true);
        } catch (err) {
          notify(err instanceof Error ? err.message : 'Unable to load video plan', 'danger');
        }
      } else {
        setLibraryPlannerVideo(null);
        setIntakeBatch([
          {
            intake: item,
            kind: 'audio',
            audio: {
              format_detected: item.format_detected || item.extension.replace('.', ''),
              format_mismatch: item.anomalies.some((a) => a.code === 'FORMAT_MISMATCH'),
              tags: item.tags,
              anomalies: item.anomalies,
            },
          },
        ]);
        setActiveBatchIdx(0);
        setIntakeFlyoutOpen(true);
      }
    },
    [notify],
  );

  // 1-Click global actions
  const handleScanVideos = useCallback(async () => {
    setBusyActions((b) => ({...b, videoScan: true}));
    try {
      const res = await scanVideoLibraries('all', false);
      setVideoRefreshToken((v) => v + 1);
      await Promise.all([loadBadgesAndCounts(), loadSystemAndSync()]);
      notify(`Scanned ${res.total_scanned} video files`, 'success');
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Video scan failed', 'danger');
    } finally {
      setBusyActions((b) => ({...b, videoScan: false}));
    }
  }, [loadBadgesAndCounts, loadSystemAndSync, notify]);

  const handleScanMusic = useCallback(async () => {
    setBusyActions((b) => ({...b, musicScan: true}));
    try {
      const [sovRes] = await Promise.all([
        triggerMusicSovereigntyScan(),
        triggerScan().catch(() => null),
      ]);
      setLastMusicScan(sovRes);
      await Promise.all([
        loadFolders(folderRoleFilter, folderSearch),
        loadBadgesAndCounts(),
        loadSystemAndSync(),
      ]);
      notify(`Scanned ${sovRes.folders_scanned} folders (${sovRes.tracks_indexed} tracks)`, 'success');
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Music scan failed', 'danger');
    } finally {
      setBusyActions((b) => ({...b, musicScan: false}));
    }
  }, [folderRoleFilter, folderSearch, loadFolders, loadBadgesAndCounts, loadSystemAndSync, notify]);

  const handleSyncArr = useCallback(async () => {
    setBusyActions((b) => ({...b, arrSync: true}));
    try {
      const res = await syncArrLibraries();
      const total =
        res.radarr.synced_movies + res.sonarr.synced_series + res.sonarr.synced_episodes;
      setVideoRefreshToken((v) => v + 1);
      await Promise.all([loadBadgesAndCounts(), loadSystemAndSync()]);
      notify(`Radarr & Sonarr synced (${total} records)`, 'success');
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Arr sync failed', 'danger');
    } finally {
      setBusyActions((b) => ({...b, arrSync: false}));
    }
  }, [loadBadgesAndCounts, loadSystemAndSync, notify]);

  const handleRunMusicAudit = useCallback(async () => {
    setBusyActions((b) => ({...b, musicAudit: true}));
    try {
      const res = await runMusicAudit();
      setMusicFindingsCount(res.total_open);
      setActiveSection('music');
      setMusicTab('auditor');
      notify(`Music audit complete: ${res.total_open} open finding(s)`, 'success');
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Music audit failed', 'danger');
    } finally {
      setBusyActions((b) => ({...b, musicAudit: false}));
    }
  }, [notify]);

  const handleRefreshJellyfin = useCallback(
    async (scope: 'music' | 'video') => {
      setBusyActions((b) => ({...b, jellyfinRefresh: true}));
      try {
        const res = await triggerJellyfinRefreshScope(scope);
        await loadSystemAndSync();
        notify(
          res.message || `Triggered Jellyfin ${scope === 'music' ? 'Music' : 'Movies & TV'} refresh`,
          'success',
        );
      } catch (err) {
        notify(err instanceof Error ? err.message : 'Jellyfin refresh failed', 'danger');
      } finally {
        setBusyActions((b) => ({...b, jellyfinRefresh: false}));
      }
    },
    [loadSystemAndSync, notify],
  );

  const handleMarkControl4Scanned = useCallback(async () => {
    setBusyActions((b) => ({...b, control4Mark: true}));
    try {
      const resp = await fetch('/api/sync/control4/rebuild', {method: 'POST'});
      if (!resp.ok) throw new Error(`Rebuild request failed (${resp.status})`);
      window.dispatchEvent(new Event('mm:c4-rebuild-started'));
      notify('Control4 Music DB rebuild started', 'info');
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Unable to start Control4 DB rebuild', 'danger');
    } finally {
      setBusyActions((b) => ({...b, control4Mark: false}));
    }
  }, [notify]);

  const handleProposalCountsChange = useCallback((counts: ProposalCounts) => {
    setPendingProposalsCount(counts.pending);
    setReadyToApplyCount(counts.approved + counts.edited);
  }, []);

  const musicTabs: Array<{id: MusicTabId; label: string; count?: number}> = [
    {id: 'folders', label: 'Folders'},
    {id: 'auditor', label: 'Anomaly Auditor', count: musicFindingsCount},
    {id: 'discs', label: 'Disc Normalizer'},
    {id: 'triage', label: 'Triage Queue', count: pendingProposalsCount},
    {id: 'apply', label: 'Apply Batch', count: readyToApplyCount},
    {id: 'aliases', label: 'Aliases'},
  ];

  const activeIntakeItem =
    intakeFlyoutOpen && intakeBatch[activeBatchIdx] ? intakeBatch[activeBatchIdx] : null;

  return (
    <FluentNavShell
      activeSection={activeSection}
      onSelectSection={setActiveSection}
      badges={{
        intake: intakeItems.filter((i) => i.status !== 'committed').length,
        video: videoNeedsActionCount,
        music: musicFindingsCount + pendingProposalsCount,
        jobs: activeJobsCount,
      }}
      topBar={
        <TopBar
          searchQuery={globalSearch}
          onSearchChange={setGlobalSearch}
          onInspectServerPath={handleInspectServerPath}
          inspectingPath={inspectingPath}
          themeMode={mode}
          onToggleTheme={toggleTheme}
          systemInfo={systemInfo}
          syncStatus={syncStatus}
          refreshingJellyfin={Boolean(busyActions.jellyfinRefresh)}
          syncingArr={Boolean(busyActions.arrSync)}
          markingControl4={Boolean(busyActions.control4Mark)}
          onRefreshJellyfin={(scope) => void handleRefreshJellyfin(scope)}
          onSyncArr={() => void handleSyncArr()}
          onMarkControl4Scanned={() => void handleMarkControl4Scanned()}
        />
      }
      overlay={
        <>
          <GlobalDragOverlay onFilesDropped={(files) => void handleFilesSelected(files)} />

          {/* Intake Batch Video Stream Planner Drawer */}
          {activeIntakeItem?.kind === 'video' && activeIntakeItem.intake.video_file_id && (
            <VideoPlanDrawer
              videoId={activeIntakeItem.intake.video_file_id}
              initialVideo={activeIntakeItem.video}
              initialPlan={activeIntakeItem.plan}
              intakeId={activeIntakeItem.intake.intake_id}
              intakeFilename={activeIntakeItem.intake.filename}
              batchIndex={activeBatchIdx}
              batchCount={intakeBatch.length}
              onSelectBatchIndex={setActiveBatchIdx}
              onJobQueued={() => {
                void loadBadgesAndCounts();
              }}
              onVideoUpdated={() => {
                setVideoRefreshToken((v) => v + 1);
                void loadBadgesAndCounts();
              }}
              onNotify={notify}
              onClose={() => setIntakeFlyoutOpen(false)}
            />
          )}

          {/* Intake Batch Audio Quick Tag & Fix Drawer */}
          {activeIntakeItem?.kind === 'audio' && (
            <AudioQuickFixFlyout
              item={activeIntakeItem}
              batchIndex={activeBatchIdx}
              batchCount={intakeBatch.length}
              onSelectBatchIndex={setActiveBatchIdx}
              onUpdated={(updated) => {
                setIntakeBatch((prev) =>
                  prev.map((entry, idx) => (idx === activeBatchIdx ? updated : entry)),
                );
                void loadBadgesAndCounts();
              }}
              onNotify={notify}
              onClose={() => setIntakeFlyoutOpen(false)}
            />
          )}

          {/* Library Video Stream Planner Drawer */}
          {libraryPlannerVideo && !intakeFlyoutOpen && (
            <VideoPlanDrawer
              videoId={libraryPlannerVideo.id}
              initialVideo={libraryPlannerVideo}
              onJobQueued={() => {
                void loadBadgesAndCounts();
              }}
              onVideoUpdated={() => {
                setVideoRefreshToken((v) => v + 1);
                void loadBadgesAndCounts();
              }}
              onNotify={notify}
              onClose={() => setLibraryPlannerVideo(null)}
            />
          )}

          {/* Acrylic Toast Banner */}
          {toast && (
            <div
              role="status"
              aria-live="polite"
              className="fixed bottom-16 md:bottom-5 right-4 z-50 fluent-acrylic rounded-[10px] px-4 py-3 max-w-[380px] flex items-center gap-2.5 text-[13px]"
            >
              {toast.tone === 'success' ? (
                <CheckCircle2 className="h-4 w-4 text-[var(--fluent-success)] shrink-0" aria-hidden="true" />
              ) : toast.tone === 'danger' ? (
                <XCircle className="h-4 w-4 text-[var(--fluent-danger)] shrink-0" aria-hidden="true" />
              ) : (
                <Info className="h-4 w-4 text-[var(--fluent-accent)] shrink-0" aria-hidden="true" />
              )}
              <span className="text-foreground flex-1">{toast.message}</span>
              <button
                type="button"
                onClick={() => setToast(null)}
                aria-label="Dismiss notification"
                className="text-muted-foreground hover:text-foreground cursor-pointer"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          )}
        </>
      }
    >
      {activeSection === 'intake' && (
        <IntakeHub
          systemInfo={systemInfo}
          syncStatus={syncStatus}
          intakeItems={intakeItems}
          uploading={uploading}
          uploadProgress={uploadProgress}
          inspectingPath={inspectingPath}
          busyActions={busyActions}
          videoNeedsRemuxCount={videoNeedsActionCount}
          musicFindingsCount={musicFindingsCount}
          activeJobsCount={activeJobsCount}
          onFilesSelected={(files) => void handleFilesSelected(files)}
          onInspectPath={handleInspectServerPath}
          onOpenIntakeItem={(item) => void handleOpenIntakeItem(item)}
          onScanVideos={() => void handleScanVideos()}
          onScanMusic={() => void handleScanMusic()}
          onSyncArr={() => void handleSyncArr()}
          onRunMusicAudit={() => void handleRunMusicAudit()}
          onNavigate={setActiveSection}
        />
      )}

      {activeSection === 'video' && (
        <VideoHubOverview
          systemInfo={systemInfo}
          runtimeSettings={runtimeSettings}
          searchQuery={debouncedSearch}
          uploading={uploading}
          uploadProgress={uploadProgress}
          refreshToken={videoRefreshToken}
          onFilesSelected={(files) => void handleFilesSelected(files)}
          onOpenPlanner={(video) => {
            setIntakeFlyoutOpen(false);
            setLibraryPlannerVideo(video);
          }}
          onRuntimeSettingsUpdated={setRuntimeSettings}
          onJobsChanged={() => void loadBadgesAndCounts()}
          onRefreshSystemInfo={() => void loadSystemAndSync()}
          onNotify={notify}
        />
      )}

      {activeSection === 'music' && (
        <section aria-label="Music workspace" className="space-y-5">
          {/* Music Workspace Header + Confirmed Segmented Tab Bar */}
          <div className="space-y-3">
            <div className="flex flex-wrap items-end justify-between gap-3">
              <div>
                <h1 className="text-[22px] font-semibold tracking-tight text-foreground">
                  Music
                </h1>
                <p className="text-[13px] text-muted-foreground mt-0.5">
                  Folder Sovereignty explorer, SQLite anomaly auditor, disc normalizer, and keyboard triage.
                </p>
              </div>
            </div>

            <MediaDropzone
              variant="compact"
              uploading={uploading}
              progress={uploadProgress}
              onFilesSelected={(files) => void handleFilesSelected(files)}
            />

            <div className="overflow-x-auto pb-1">
              <FluentSegmentedControl
                options={musicTabs}
                value={musicTab}
                onChange={setMusicTab}
                ariaLabel="Music tools"
              />
            </div>
          </div>

          <div className={cn('min-w-0')}>
            {musicTab === 'folders' && (
              <FoldersExplorer
                systemInfo={systemInfo}
                foldersResponse={foldersResponse}
                lastScan={lastMusicScan}
                roleFilter={folderRoleFilter}
                onRoleFilterChange={setFolderRoleFilter}
                searchQuery={folderSearch}
                onSearchChange={setFolderSearch}
                loading={foldersLoading}
                scanning={Boolean(busyActions.musicScan)}
                onTriggerScan={() => void handleScanMusic()}
              />
            )}

            {musicTab === 'auditor' && (
              <MusicAnomalyAuditor
                onTriggerScan={() => void handleScanMusic()}
                onFindingsApplied={() => {
                  void loadBadgesAndCounts();
                  void loadSystemAndSync();
                }}
              />
            )}

            {musicTab === 'discs' && (
              <DiscNormalizerView onTriggerScan={() => void handleScanMusic()} />
            )}

            {musicTab === 'triage' && (
              <TriageQueue
                summary={summary}
                onTriggerScan={() => void handleScanMusic()}
                onCountsChange={handleProposalCountsChange}
              />
            )}

            {musicTab === 'apply' && (
              <ExecuteBatch
                onNavigateTriage={() => setMusicTab('triage')}
                onNavigateHistory={() => setActiveSection('jobs')}
                onBatchComplete={() => {
                  void loadBadgesAndCounts();
                  void loadSystemAndSync();
                }}
              />
            )}

            {musicTab === 'aliases' && <Aliases />}
          </div>
        </section>
      )}

      {activeSection === 'jobs' && (
        <JobsAndRollback
          onRefreshSystemInfo={() => void loadSystemAndSync()}
          onNotify={notify}
        />
      )}

      {activeSection === 'settings' && (
        <SettingsIntegrations
          systemInfo={systemInfo}
          syncStatus={syncStatus}
          runtimeSettings={runtimeSettings}
          onRuntimeSettingsUpdated={setRuntimeSettings}
          onRefreshSystemInfo={() => void loadSystemAndSync()}
          onRefreshJellyfin={(scope) => void handleRefreshJellyfin(scope)}
          onSyncArr={() => void handleSyncArr()}
          onMarkControl4Scanned={() => void handleMarkControl4Scanned()}
          onNotify={notify}
        />
      )}
      <div className="fixed bottom-4 right-4 left-4 sm:left-auto z-30 flex flex-col-reverse gap-2.5 sm:w-[352px] max-h-[calc(100dvh-2rem)] pointer-events-none">
        <C4RebuildToast />
        <MusicBatchToast />
        <VideoQueueToast />
        <ScanProgressToast />
      </div>
    </FluentNavShell>
  );
}
