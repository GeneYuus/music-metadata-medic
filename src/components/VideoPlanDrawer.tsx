import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Download,
  Film,
  FolderInput,
  HardDrive,
  Play,
  Shield,
  X,
} from 'lucide-react';
import {useCallback, useEffect, useState} from 'react';
import {
  commitIntakeItem,
  confirmVideoOrigin,
  enqueueVideoJobs,
  fetchVideoPlan,
  getIntakeDownloadUrl,
  type VideoFileRecord,
  type VideoPlanResponse,
} from '../lib/api';
import {FluentStatusBadge, FluentToggleSwitch} from './FluentControls';

const ORIGIN_LANGUAGE_OPTIONS = [
  {code: 'eng', label: 'English (eng)'},
  {code: 'jpn', label: 'Japanese (jpn)'},
  {code: 'kor', label: 'Korean (kor)'},
  {code: 'fra', label: 'French (fra)'},
  {code: 'spa', label: 'Spanish (spa)'},
  {code: 'ita', label: 'Italian (ita)'},
  {code: 'deu', label: 'German (deu)'},
  {code: 'zho', label: 'Chinese (zho)'},
  {code: 'rus', label: 'Russian (rus)'},
  {code: 'por', label: 'Portuguese (por)'},
  {code: 'hin', label: 'Hindi (hin)'},
  {code: 'swe', label: 'Swedish (swe)'},
  {code: 'dan', label: 'Danish (dan)'},
];

export interface VideoPlanDrawerProps {
  videoId: number;
  initialVideo?: VideoFileRecord | null;
  initialPlan?: VideoPlanResponse | null;
  intakeId?: string | null;
  intakeFilename?: string | null;
  batchIndex?: number;
  batchCount?: number;
  onSelectBatchIndex?: (idx: number) => void;
  onJobQueued: () => void;
  onVideoUpdated: () => void;
  onNotify: (message: string, tone?: 'success' | 'danger' | 'info') => void;
  onClose: () => void;
}

function formatBytes(bytes?: number | null): string {
  if (!bytes || bytes <= 0) return '—';
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function rokuTone(status?: string): 'success' | 'warning' | 'danger' | 'info' | 'neutral' {
  if (status === 'DIRECT_PLAY_READY') return 'success';
  if (status === 'REMUX_AUDIO_ONLY' || status === 'REVIEW_REQUIRED') return 'warning';
  if (status === 'VIDEO_TRANSCODE_NEEDED') return 'danger';
  return 'neutral';
}

function rokuLabel(status?: string): string {
  if (status === 'DIRECT_PLAY_READY') return 'Direct Play Ready';
  if (status === 'REMUX_AUDIO_ONLY') return 'Remux Recommended';
  if (status === 'VIDEO_TRANSCODE_NEEDED') return 'Video Transcode Needed';
  if (status === 'REVIEW_REQUIRED') return 'Review Required';
  return status || 'Inspecting';
}

export function VideoPlanDrawer({
  videoId,
  initialVideo,
  initialPlan,
  intakeId,
  intakeFilename,
  batchIndex = 0,
  batchCount = 1,
  onSelectBatchIndex,
  onJobQueued,
  onVideoUpdated,
  onNotify,
  onClose,
}: VideoPlanDrawerProps) {
  const [plan, setPlan] = useState<VideoPlanResponse | null>(initialPlan ?? null);
  const [video, setVideo] = useState<VideoFileRecord | null>(
    initialVideo ?? initialPlan?.video ?? null,
  );
  const [loading, setLoading] = useState(!initialPlan);
  const [keepLossless, setKeepLossless] = useState(Boolean(initialPlan?.keep_lossless));
  const [defaultOriginal, setDefaultOriginal] = useState(
    (initialPlan?.foreign_default_audio ?? 'original') === 'original',
  );
  const [allowTranscode, setAllowTranscode] = useState(false);
  const [selectedLang, setSelectedLang] = useState(
    initialVideo?.origin_lang && initialVideo.origin_lang !== 'und'
      ? initialVideo.origin_lang
      : 'eng',
  );
  const [confirmingOrigin, setConfirmingOrigin] = useState(false);
  const [queueing, setQueueing] = useState(false);
  const [commitLib, setCommitLib] = useState<'movies' | 'tv'>('movies');
  const [committing, setCommitting] = useState(false);
  const [committedPath, setCommittedPath] = useState<string | null>(null);

  const loadPlan = useCallback(
    async (opts?: {keepLossless?: boolean; defaultAudio?: 'original' | 'english'}) => {
      setLoading(true);
      try {
        const res = await fetchVideoPlan(videoId, opts);
        setPlan(res);
        if (res.video) {
          setVideo(res.video);
          if (res.video.origin_lang && res.video.origin_lang !== 'und') {
            setSelectedLang(res.video.origin_lang);
          }
        }
      } catch (err) {
        onNotify(err instanceof Error ? err.message : 'Failed to load stream plan', 'danger');
      } finally {
        setLoading(false);
      }
    },
    [videoId, onNotify],
  );

  useEffect(() => {
    void loadPlan({
      keepLossless,
      defaultAudio: defaultOriginal ? 'original' : 'english',
    });
  }, [videoId, keepLossless, defaultOriginal, loadPlan]);

  useEffect(() => {
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleEsc);
    return () => window.removeEventListener('keydown', handleEsc);
  }, [onClose]);

  const handleConfirmOrigin = async () => {
    setConfirmingOrigin(true);
    try {
      const res = await confirmVideoOrigin(videoId, {
        origin_lang: selectedLang,
        default_audio: defaultOriginal ? 'original' : 'english',
      });
      setVideo(res.video);
      setPlan(res.plan);
      onVideoUpdated();
      onNotify(`Confirmed origin language: ${res.video.origin_lang_name}`, 'success');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed to confirm origin', 'danger');
    } finally {
      setConfirmingOrigin(false);
    }
  };

  const handleQueueRemux = async () => {
    setQueueing(true);
    try {
      const res = await enqueueVideoJobs({
        video_file_ids: [videoId],
        allow_video_transcode: allowTranscode,
        keep_lossless: keepLossless,
        foreign_default_audio: defaultOriginal ? 'original' : 'english',
      });
      onJobQueued();
      onNotify(
        res.enqueued > 0
          ? `Queued remux job for ${video?.title || intakeFilename || `Video #${videoId}`}`
          : 'Job is already queued or running',
        'success',
      );
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Unable to queue job', 'danger');
    } finally {
      setQueueing(false);
    }
  };

  const handleCommitToLibrary = async () => {
    if (!intakeId) return;
    setCommitting(true);
    try {
      const res = await commitIntakeItem(intakeId, {
        library: commitLib,
        trigger_refresh: true,
      });
      setCommittedPath(res.committed_path);
      onVideoUpdated();
      onNotify(`Moved to ${commitLib === 'movies' ? 'Movies' : 'TV'} library`, 'success');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed to move video', 'danger');
    } finally {
      setCommitting(false);
    }
  };

  const reviewLocked =
    plan?.roku_status === 'REVIEW_REQUIRED' || Boolean(plan?.origin?.review_required);
  const transcodeLocked = Boolean(plan?.video_transcode_needed) && !allowTranscode;
  const preflight = plan?.disk_preflight;
  const currentStreams = video?.streams || [];
  const audioPlan = plan?.audio_plan || [];
  const subtitlePlan = plan?.subtitle_plan || [];
  const droppedStreams = plan?.dropped_streams || [];

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/55 backdrop-blur-xs">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Interactive Stream Planner"
        className="fluent-acrylic w-full max-w-[760px] h-full flex flex-col rounded-l-[12px] overflow-hidden"
      >
        {/* Header */}
        <div className="px-5 py-4 border-b border-border space-y-3 shrink-0">
          <div className="flex items-start justify-between gap-3">
            <div className="flex items-center gap-2.5 min-w-0">
              <div className="h-9 w-9 rounded-[8px] bg-[var(--fluent-accent-surface)] text-[var(--fluent-accent)] flex items-center justify-center shrink-0">
                <Film className="h-4 w-4" aria-hidden="true" />
              </div>
              <div className="min-w-0">
                <h2 className="text-[15px] font-semibold text-foreground truncate">
                  {video?.title || intakeFilename || `Video #${videoId}`}
                </h2>
                <p className="text-[12px] text-muted-foreground font-mono truncate">
                  {video?.file_path || 'Inspecting streams…'}
                </p>
              </div>
            </div>

            <button
              type="button"
              onClick={onClose}
              aria-label="Close stream planner"
              className="fluent-btn-secondary h-8 w-8 inline-flex items-center justify-center shrink-0 cursor-pointer"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>

          {batchCount > 1 && onSelectBatchIndex && (
            <div className="flex items-center justify-between gap-2 px-3 py-1.5 rounded-[6px] bg-[var(--fluent-layer-1)] border border-border text-[12px]">
              <span className="text-muted-foreground">
                Intake Batch{' '}
                <strong className="fluent-tabular text-foreground">
                  {batchIndex + 1} / {batchCount}
                </strong>
              </span>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  disabled={batchIndex <= 0}
                  onClick={() => onSelectBatchIndex(batchIndex - 1)}
                  className="fluent-btn-secondary h-6 w-6 inline-flex items-center justify-center cursor-pointer disabled:opacity-40"
                  aria-label="Previous file"
                >
                  <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  disabled={batchIndex >= batchCount - 1}
                  onClick={() => onSelectBatchIndex(batchIndex + 1)}
                  className="fluent-btn-secondary h-6 w-6 inline-flex items-center justify-center cursor-pointer disabled:opacity-40"
                  aria-label="Next file"
                >
                  <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            </div>
          )}

          {/* Status & Foreign Film Shield Row */}
          <div className="flex flex-wrap items-center gap-2">
            <FluentStatusBadge tone={rokuTone(plan?.roku_status || video?.roku_status)}>
              {rokuLabel(plan?.roku_status || video?.roku_status)}
            </FluentStatusBadge>

            {(video?.is_foreign_film || plan?.origin?.is_foreign_film) && (
              <FluentStatusBadge tone="info">
                <Shield className="h-3 w-3" aria-hidden="true" />
                <span>
                  Foreign Protected · {video?.origin_lang_name || plan?.origin?.origin_lang}
                </span>
              </FluentStatusBadge>
            )}

            {plan?.video_plan && (
              <FluentStatusBadge
                tone={plan.video_plan.action === 'copy' ? 'info' : 'danger'}
              >
                {plan.video_plan.action === 'copy'
                  ? 'Lossless -c:v copy'
                  : `Transcode -> ${plan.video_plan.target_codec || 'H.264'}`}
              </FluentStatusBadge>
            )}
          </div>
        </div>

        {/* Scrollable Content */}
        <div className="flex-1 overflow-y-auto px-5 py-4 space-y-5">
          {/* Origin Language Override / Unlock Review Required */}
          <div className="fluent-card p-3.5 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-[13px] font-semibold text-foreground">
                  Origin Language &amp; Foreign-Film Shield
                </h3>
                <p className="text-[12px] text-muted-foreground">
                  {reviewLocked
                    ? 'Confirm the film’s original language to unlock remuxing.'
                    : `Source: ${video?.origin_source || plan?.origin?.origin_source || 'forensic'}`}
                </p>
              </div>
              <div className="flex items-center gap-2">
                <select
                  aria-label="Origin language"
                  value={selectedLang}
                  onChange={(e) => setSelectedLang(e.target.value)}
                  className="fluent-input h-[32px] px-2.5 text-[12px]"
                >
                  {ORIGIN_LANGUAGE_OPTIONS.map((opt) => (
                    <option key={opt.code} value={opt.code}>
                      {opt.label}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  disabled={confirmingOrigin}
                  onClick={() => void handleConfirmOrigin()}
                  className="fluent-btn-secondary h-[32px] px-3 text-[12px] font-medium whitespace-nowrap cursor-pointer disabled:opacity-50"
                >
                  {confirmingOrigin ? 'Saving…' : 'Confirm Origin'}
                </button>
              </div>
            </div>
          </div>

          {/* Interactive Fluent Toggle Controls */}
          <div className="fluent-card p-4 space-y-3.5">
            <FluentToggleSwitch
              checked={defaultOriginal}
              onChange={setDefaultOriginal}
              label="Default Audio: Original Language"
              description={
                defaultOriginal
                  ? 'Original language audio is flagged default; English dub kept secondary.'
                  : 'English dub is flagged default; original language audio remains protected.'
              }
            />
            <div className="border-t border-border pt-3">
              <FluentToggleSwitch
                checked={keepLossless}
                onChange={setKeepLossless}
                label="Preserve Lossless Audio for HTPC"
                description="Retains TrueHD/DTS-HD MA alongside Roku-native AC3 5.1 + AAC 2.0."
              />
            </div>
            {plan?.video_transcode_needed && (
              <div className="border-t border-border pt-3">
                <FluentToggleSwitch
                  checked={allowTranscode}
                  onChange={setAllowTranscode}
                  label="Allow Video Transcode (Opt-in)"
                  description="Required for incompatible video codecs (VC-1, MPEG-2, DivX)."
                />
              </div>
            )}
          </div>

          {/* Side-by-Side Current Streams vs Planned Roku Output */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {/* Current Streams */}
            <div className="fluent-card p-3.5 space-y-2.5">
              <div className="flex items-center justify-between">
                <h3 className="text-[12px] font-semibold text-foreground">Current Streams</h3>
                <span className="fluent-tabular text-[11px] text-muted-foreground">
                  {currentStreams.length} track{currentStreams.length === 1 ? '' : 's'}
                </span>
              </div>
              {loading && currentStreams.length === 0 ? (
                <p className="text-[12px] text-muted-foreground">Loading stream table…</p>
              ) : currentStreams.length === 0 ? (
                <p className="text-[12px] text-muted-foreground">
                  No embedded streams detected by ffprobe.
                </p>
              ) : (
                <ul className="divide-y divide-border text-[12px]">
                  {currentStreams.map((s) => (
                    <li
                      key={`${s.stream_index}-${s.codec_type}`}
                      className="py-2 flex items-start justify-between gap-2"
                    >
                      <div className="min-w-0">
                        <div className="font-medium text-foreground">
                          <span className="fluent-tabular text-muted-foreground mr-1.5">
                            #{s.stream_index}
                          </span>
                          <span className="uppercase">{s.codec_name}</span>
                          {s.codec_type === 'video' && s.width && s.height
                            ? ` · ${s.width}×${s.height}`
                            : ''}
                          {s.codec_type === 'audio' && s.channels ? ` · ${s.channels}ch` : ''}
                        </div>
                        <div className="text-[11px] text-muted-foreground truncate">
                          {s.codec_type}
                          {s.language ? ` · ${s.language.toUpperCase()}` : ''}
                          {s.title ? ` · ${s.title}` : ''}
                        </div>
                      </div>
                      {s.is_default && (
                        <span className="text-[10px] text-[var(--fluent-accent)] font-medium shrink-0">
                          Default
                        </span>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </div>

            {/* Planned Roku Output */}
            <div className="fluent-card p-3.5 space-y-2.5">
              <div className="flex items-center justify-between">
                <h3 className="text-[12px] font-semibold text-foreground">Planned Roku Output</h3>
                <ArrowRight className="h-3.5 w-3.5 text-[var(--fluent-accent)]" aria-hidden="true" />
              </div>

              {loading && !plan ? (
                <p className="text-[12px] text-muted-foreground">Computing Roku plan…</p>
              ) : (
                <div className="space-y-2.5 text-[12px]">
                  {plan?.video_plan && (
                    <div className="px-2.5 py-2 rounded-[6px] bg-[var(--fluent-layer-1)] border border-border">
                      <div className="font-medium text-foreground">
                        Video: {plan.video_plan.action === 'copy' ? 'Direct Copy (-c:v copy)' : `Encode (${plan.video_plan.target_codec || 'H.264'})`}
                      </div>
                      {plan.video_plan.reason && (
                        <p className="text-[11px] text-muted-foreground mt-0.5">
                          {plan.video_plan.reason}
                        </p>
                      )}
                    </div>
                  )}

                  {audioPlan.length > 0 && (
                    <ul className="divide-y divide-border">
                      {audioPlan.map((a, idx) => (
                        <li key={`a-${idx}`} className="py-1.5 flex items-center justify-between gap-2">
                          <div className="min-w-0">
                            <div className="font-medium text-foreground">
                              {(a.codec || 'ac3').toUpperCase()}
                              {a.channels ? ` ${a.channels}ch` : ''}
                              {a.language ? ` · ${a.language.toUpperCase()}` : ''}
                            </div>
                            <div className="text-[11px] text-muted-foreground truncate">
                              {a.role} {a.action === 'copy' ? '(copy)' : '(encode)'}
                            </div>
                          </div>
                          {a.is_default && (
                            <span className="text-[10px] text-[var(--fluent-success)] font-medium shrink-0">
                              Default
                            </span>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}

                  {subtitlePlan.length > 0 && (
                    <div className="pt-1 border-t border-border">
                      <div className="text-[11px] font-medium text-muted-foreground mb-1">
                        Kept Subtitles
                      </div>
                      {subtitlePlan.map((sub, idx) => (
                        <div key={`sub-${idx}`} className="text-[11px] text-foreground-secondary">
                          {(sub.codec || 'srt').toUpperCase()} · {(sub.language || 'eng').toUpperCase()}
                          {sub.is_forced ? ' (Forced)' : ''}
                        </div>
                      ))}
                    </div>
                  )}

                  {droppedStreams.length > 0 && (
                    <div className="pt-1 border-t border-border">
                      <div className="text-[11px] font-medium text-muted-foreground mb-1">
                        Dropped Incompatible / Cover Streams ({droppedStreams.length})
                      </div>
                      <div className="text-[11px] text-muted-foreground">
                        {droppedStreams
                          .map((d) => `${d.codec_name.toUpperCase()} (#${d.stream_index})`)
                          .join(', ')}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* Preflight Staging & Space Check */}
          <div className="fluent-card p-3.5 flex flex-wrap items-center justify-between gap-3 text-[12px]">
            <div className="flex items-center gap-2.5">
              <HardDrive className="h-4 w-4 text-muted-foreground shrink-0" aria-hidden="true" />
              <div>
                <div className="font-medium text-foreground">
                  Staging Route: {preflight?.staging_root || '/staging'}{' '}
                  <span className="text-muted-foreground font-normal">
                    (ALWAYS_USE_STAGING={preflight?.always_use_staging === false ? 'false' : 'true'})
                  </span>
                </div>
                <div className="text-[11px] text-muted-foreground fluent-tabular">
                  Estimated: {formatBytes(preflight?.estimated_output_bytes ?? video?.size_bytes)} ·
                  Required Free: {preflight?.required_free_gb?.toFixed(2) ?? '—'} GB
                </div>
              </div>
            </div>
            <FluentStatusBadge
              tone={preflight?.sufficient_space === false ? 'danger' : 'success'}
            >
              {preflight?.sufficient_space === false ? (
                <AlertTriangle className="h-3 w-3" aria-hidden="true" />
              ) : (
                <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
              )}
              <span>{preflight?.sufficient_space === false ? 'Low Space' : 'Preflight OK'}</span>
            </FluentStatusBadge>
          </div>

          {/* Intake Move-to-Library Controls */}
          {intakeId && (
            <div className="fluent-card p-3.5 flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2 text-[12px]">
                <FolderInput className="h-4 w-4 text-[var(--fluent-accent)]" aria-hidden="true" />
                <span className="font-medium text-foreground">Commit Intake to Library</span>
              </div>
              {committedPath ? (
                <span className="text-[12px] text-[var(--fluent-success)] font-mono truncate max-w-[320px]">
                  Moved: {committedPath}
                </span>
              ) : (
                <div className="flex items-center gap-2">
                  <select
                    aria-label="Target video library"
                    value={commitLib}
                    onChange={(e) => setCommitLib(e.target.value as 'movies' | 'tv')}
                    className="fluent-input h-[30px] px-2 text-[12px]"
                  >
                    <option value="movies">/media/movies</option>
                    <option value="tv">/media/tv</option>
                  </select>
                  <button
                    type="button"
                    disabled={committing}
                    onClick={() => void handleCommitToLibrary()}
                    className="fluent-btn-secondary h-[30px] px-3 text-[12px] font-medium cursor-pointer disabled:opacity-50"
                  >
                    {committing ? 'Moving…' : 'Move to Library'}
                  </button>
                </div>
              )}
            </div>
          )}
        </div>

        {/* Footer Actions */}
        <div className="px-5 py-3.5 border-t border-border flex flex-wrap items-center justify-between gap-2 shrink-0 bg-[var(--fluent-canvas)]/45">
          <div className="flex items-center gap-2">
            {intakeId && (
              <a
                href={getIntakeDownloadUrl(intakeId)}
                download={intakeFilename || 'video.mkv'}
                className="fluent-btn-secondary h-[34px] px-3 text-[12px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap"
              >
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Download</span>
              </a>
            )}
          </div>

          <button
            type="button"
            disabled={queueing || reviewLocked || transcodeLocked || preflight?.sufficient_space === false}
            onClick={() => void handleQueueRemux()}
            className="fluent-btn-primary h-[34px] px-4 text-[12px] inline-flex items-center gap-1.5 whitespace-nowrap cursor-pointer disabled:opacity-45"
          >
            <Play className="h-3.5 w-3.5" aria-hidden="true" />
            <span>
              {queueing
                ? 'Queueing…'
                : intakeId
                  ? 'Convert / Remux Now'
                  : 'Queue Remux'}
            </span>
          </button>
        </div>
      </div>
    </div>
  );
}
