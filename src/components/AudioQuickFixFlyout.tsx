import {
  AlertTriangle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Download,
  FolderInput,
  Music2,
  Save,
  X,
} from 'lucide-react';
import {useEffect, useState} from 'react';
import {
  applyIntakeAudioTags,
  commitIntakeItem,
  getIntakeDownloadUrl,
  type IntakeAudioTags,
  type IntakeInspectResponse,
} from '../lib/api';
import {FluentStatusBadge, FluentToggleSwitch} from './FluentControls';

export interface AudioQuickFixFlyoutProps {
  item: IntakeInspectResponse;
  batchIndex: number;
  batchCount: number;
  onSelectBatchIndex: (index: number) => void;
  onUpdated: (next: IntakeInspectResponse) => void;
  onNotify: (message: string, tone?: 'success' | 'danger' | 'info') => void;
  onClose: () => void;
}

function formatBytes(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${bytes} B`;
}

export function AudioQuickFixFlyout({
  item,
  batchIndex,
  batchCount,
  onSelectBatchIndex,
  onUpdated,
  onNotify,
  onClose,
}: AudioQuickFixFlyoutProps) {
  const initialTags: IntakeAudioTags = item.audio?.tags || item.intake.tags;
  const [albumArtist, setAlbumArtist] = useState(initialTags.album_artist || '');
  const [artist, setArtist] = useState(initialTags.artist || '');
  const [album, setAlbum] = useState(initialTags.album || '');
  const [title, setTitle] = useState(initialTags.title || '');
  const [year, setYear] = useState(initialTags.year ? String(initialTags.year) : '');
  const [discNo, setDiscNo] = useState(initialTags.disc_no ? String(initialTags.disc_no) : '');
  const [trackNo, setTrackNo] = useState(initialTags.track_no ? String(initialTags.track_no) : '');
  const [id3v23, setId3v23] = useState(true);
  const [stripMbIds, setStripMbIds] = useState(true);
  const [subfolder, setSubfolder] = useState('');

  const [saving, setSaving] = useState(false);
  const [committing, setCommitting] = useState(false);

  useEffect(() => {
    const t = item.audio?.tags || item.intake.tags;
    setAlbumArtist(t.album_artist || '');
    setArtist(t.artist || '');
    setAlbum(t.album || '');
    setTitle(t.title || '');
    setYear(t.year ? String(t.year) : '');
    setDiscNo(t.disc_no ? String(t.disc_no) : '');
    setTrackNo(t.track_no ? String(t.track_no) : '');
    const defaultFolder = [t.album_artist || t.artist, t.album].filter(Boolean).join('/');
    setSubfolder(defaultFolder);
  }, [item]);

  useEffect(() => {
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleEsc);
    return () => window.removeEventListener('keydown', handleEsc);
  }, [onClose]);

  const anomalies = item.audio?.anomalies || item.intake.anomalies || [];

  const handleApplyFix = async () => {
    setSaving(true);
    try {
      const res = await applyIntakeAudioTags(item.intake.intake_id, {
        album_artist: albumArtist.trim(),
        artist: artist.trim(),
        album: album.trim(),
        title: title.trim(),
        year: year.trim() ? Number(year) : null,
        disc_no: discNo.trim() ? Number(discNo) : null,
        track_no: trackNo.trim() ? Number(trackNo) : null,
        id3v23,
        strip_mb_ids: stripMbIds,
      });
      onUpdated({
        ...item,
        intake: res.intake,
        audio: res.audio,
      });
      onNotify(`Saved tags for ${item.intake.filename}`, 'success');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed to save audio tags', 'danger');
    } finally {
      setSaving(false);
    }
  };

  const handleMoveToMusic = async () => {
    setCommitting(true);
    try {
      const res = await commitIntakeItem(item.intake.intake_id, {
        library: 'music',
        subfolder: subfolder.trim() || undefined,
        trigger_refresh: true,
      });
      onUpdated({
        ...item,
        intake: res.intake,
      });
      onNotify(`Moved to Music library: ${res.committed_path}`, 'success');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed to move audio file', 'danger');
    } finally {
      setCommitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/55 backdrop-blur-xs">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Quick Audio Tag and Fix"
        className="fluent-acrylic w-full max-w-[540px] h-full flex flex-col rounded-l-[12px] overflow-hidden"
      >
        {/* Header + Multi-File Batch Switcher */}
        <div className="px-5 py-4 border-b border-border space-y-3 shrink-0">
          <div className="flex items-start justify-between gap-3">
            <div className="flex items-center gap-2.5 min-w-0">
              <div className="h-8 w-8 rounded-[6px] bg-[var(--fluent-success-surface)] text-[var(--fluent-success)] flex items-center justify-center shrink-0">
                <Music2 className="h-4 w-4" aria-hidden="true" />
              </div>
              <div className="min-w-0">
                <h2 className="text-[15px] font-semibold text-foreground truncate">
                  Quick Tag &amp; Fix
                </h2>
                <p className="text-[12px] text-muted-foreground truncate">
                  {item.intake.filename}
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close drawer"
              className="fluent-btn-secondary h-8 w-8 inline-flex items-center justify-center shrink-0 cursor-pointer"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>

          {batchCount > 1 && (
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
                  aria-label="Previous intake file"
                >
                  <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  disabled={batchIndex >= batchCount - 1}
                  onClick={() => onSelectBatchIndex(batchIndex + 1)}
                  className="fluent-btn-secondary h-6 w-6 inline-flex items-center justify-center cursor-pointer disabled:opacity-40"
                  aria-label="Next intake file"
                >
                  <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            </div>
          )}
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto px-5 py-4 space-y-5">
          {/* Format & Status Strip */}
          <div className="flex flex-wrap items-center gap-2 text-[12px]">
            <FluentStatusBadge tone={item.audio?.format_mismatch ? 'danger' : 'success'}>
              {item.audio?.format_mismatch ? (
                <AlertTriangle className="h-3 w-3" aria-hidden="true" />
              ) : (
                <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
              )}
              <span>
                Magic: {(item.audio?.format_detected || item.intake.format_detected || 'audio').toUpperCase()}
              </span>
            </FluentStatusBadge>
            <span className="fluent-tabular text-muted-foreground">
              {formatBytes(item.intake.size_bytes)}
            </span>
            <span aria-hidden="true" className="text-muted-foreground">
              ·
            </span>
            <span className="text-muted-foreground capitalize">
              Status: {item.intake.status}
            </span>
          </div>

          {/* Anomalies */}
          {anomalies.length > 0 && (
            <div className="space-y-2">
              <h3 className="text-[12px] font-semibold text-foreground">Detected Checks</h3>
              <div className="space-y-1.5">
                {anomalies.map((a, idx) => (
                  <div
                    key={`${a.code}-${idx}`}
                    className="fluent-card px-3 py-2 text-[12px] flex items-start gap-2"
                  >
                    <AlertTriangle
                      className="h-3.5 w-3.5 text-[var(--fluent-warning)] shrink-0 mt-0.5"
                      aria-hidden="true"
                    />
                    <span className="text-foreground-secondary">{a.summary}</span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Inline Tag Editor */}
          <div className="space-y-3">
            <h3 className="text-[12px] font-semibold text-foreground">Embedded Tags</h3>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <label className="space-y-1 block">
                <span className="text-[12px] text-muted-foreground">Album Artist</span>
                <input
                  type="text"
                  value={albumArtist}
                  onChange={(e) => setAlbumArtist(e.target.value)}
                  className="fluent-input w-full h-[34px] px-2.5 text-[13px]"
                />
              </label>
              <label className="space-y-1 block">
                <span className="text-[12px] text-muted-foreground">Artist</span>
                <input
                  type="text"
                  value={artist}
                  onChange={(e) => setArtist(e.target.value)}
                  className="fluent-input w-full h-[34px] px-2.5 text-[13px]"
                />
              </label>
              <label className="space-y-1 block sm:col-span-2">
                <span className="text-[12px] text-muted-foreground">Album</span>
                <input
                  type="text"
                  value={album}
                  onChange={(e) => setAlbum(e.target.value)}
                  className="fluent-input w-full h-[34px] px-2.5 text-[13px]"
                />
              </label>
              <label className="space-y-1 block sm:col-span-2">
                <span className="text-[12px] text-muted-foreground">Title</span>
                <input
                  type="text"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  className="fluent-input w-full h-[34px] px-2.5 text-[13px]"
                />
              </label>
              <label className="space-y-1 block">
                <span className="text-[12px] text-muted-foreground">Year</span>
                <input
                  type="number"
                  value={year}
                  onChange={(e) => setYear(e.target.value)}
                  className="fluent-input fluent-tabular w-full h-[34px] px-2.5 text-[13px]"
                />
              </label>
              <div className="grid grid-cols-2 gap-2">
                <label className="space-y-1 block">
                  <span className="text-[12px] text-muted-foreground">Disc</span>
                  <input
                    type="number"
                    min={1}
                    value={discNo}
                    onChange={(e) => setDiscNo(e.target.value)}
                    className="fluent-input fluent-tabular w-full h-[34px] px-2.5 text-[13px]"
                  />
                </label>
                <label className="space-y-1 block">
                  <span className="text-[12px] text-muted-foreground">Track</span>
                  <input
                    type="number"
                    min={1}
                    value={trackNo}
                    onChange={(e) => setTrackNo(e.target.value)}
                    className="fluent-input fluent-tabular w-full h-[34px] px-2.5 text-[13px]"
                  />
                </label>
              </div>
            </div>
          </div>

          {/* Writer Options */}
          <div className="fluent-card p-3.5 space-y-3">
            <FluentToggleSwitch
              checked={id3v23}
              onChange={setId3v23}
              label="Save MP3 as ID3v2.3"
              description="Ensures Control4 SMB and hardware players read tags reliably."
            />
            <div className="border-t border-border pt-3">
              <FluentToggleSwitch
                checked={stripMbIds}
                onChange={setStripMbIds}
                label="Strip Stale MusicBrainz IDs"
                description="Prevents Jellyfin from overriding your Album Artist edits."
              />
            </div>
          </div>

          {/* Commit Target Subfolder */}
          {item.intake.source === 'intake' && item.intake.status !== 'committed' && (
            <div className="space-y-1.5">
              <label className="block space-y-1">
                <span className="text-[12px] text-muted-foreground">
                  Music Library Subfolder (under /media/music)
                </span>
                <input
                  type="text"
                  value={subfolder}
                  onChange={(e) => setSubfolder(e.target.value)}
                  placeholder="Artist/Album"
                  className="fluent-input w-full h-[34px] px-2.5 text-[13px]"
                />
              </label>
            </div>
          )}

          {item.intake.committed_path && (
            <div className="fluent-card px-3.5 py-2.5 text-[12px] text-[var(--fluent-success)] flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span className="truncate">Committed to {item.intake.committed_path}</span>
            </div>
          )}
        </div>

        {/* Footer Actions */}
        <div className="px-5 py-3.5 border-t border-border flex flex-wrap items-center justify-between gap-2 shrink-0 bg-[var(--fluent-canvas)]/45">
          <div className="flex items-center gap-2">
            <a
              href={getIntakeDownloadUrl(item.intake.intake_id)}
              download={item.intake.filename}
              className="fluent-btn-secondary h-[34px] px-3 text-[12px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap"
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Download</span>
            </a>
            {item.intake.source === 'intake' && item.intake.status !== 'committed' && (
              <button
                type="button"
                disabled={committing}
                onClick={() => void handleMoveToMusic()}
                className="fluent-btn-secondary h-[34px] px-3 text-[12px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap cursor-pointer disabled:opacity-50"
              >
                <FolderInput className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{committing ? 'Moving…' : 'Move to Music'}</span>
              </button>
            )}
          </div>

          <button
            type="button"
            disabled={saving}
            onClick={() => void handleApplyFix()}
            className="fluent-btn-primary h-[34px] px-4 text-[12px] inline-flex items-center gap-1.5 whitespace-nowrap cursor-pointer disabled:opacity-50"
          >
            <Save className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{saving ? 'Applying…' : 'Apply Fix'}</span>
          </button>
        </div>
      </div>
    </div>
  );
}
