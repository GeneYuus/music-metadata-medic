import {
  FileAudio2,
  FileVideo2,
  FolderOpen,
  RefreshCw,
  ScanSearch,
  ShieldCheck,
  Upload,
} from 'lucide-react';
import {useEffect, useRef, useState, type ChangeEvent, type DragEvent} from 'react';
import {cn} from '../lib/utils';
import {FluentProgressBar} from './FluentControls';

export interface ActiveUploadProgress {
  filename: string;
  fileIndex: number;
  totalFiles: number;
  percent: number;
  mbps: number;
}

export interface MediaDropzoneProps {
  variant?: 'full' | 'compact';
  uploading: boolean;
  progress: ActiveUploadProgress | null;
  onFilesSelected: (files: File[]) => void;
  onScanVideos?: () => void;
  onScanMusic?: () => void;
  onSyncArr?: () => void;
  onRunMusicAudit?: () => void;
  busyActions?: {
    videoScan?: boolean;
    musicScan?: boolean;
    arrSync?: boolean;
    musicAudit?: boolean;
  };
  className?: string;
}

const ACCEPTED_EXTS =
  '.mkv,.mp4,.mov,.avi,.ts,.m4v,.flac,.mp3,.m4a,.dsf,.wav,.ogg,.opus';

export function MediaDropzone({
  variant = 'full',
  uploading,
  progress,
  onFilesSelected,
  onScanVideos,
  onScanMusic,
  onSyncArr,
  onRunMusicAudit,
  busyActions,
  className,
}: MediaDropzoneProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [draggingOver, setDraggingOver] = useState(false);

  const handleInputChange = (e: ChangeEvent<HTMLInputElement>) => {
    const list = e.target.files ? Array.from(e.target.files) : [];
    if (list.length > 0) {
      onFilesSelected(list);
    }
    e.target.value = '';
  };

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setDraggingOver(false);
    const list = e.dataTransfer?.files ? Array.from(e.dataTransfer.files) : [];
    if (list.length > 0) {
      onFilesSelected(list);
    }
  };

  if (variant === 'compact') {
    return (
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDraggingOver(true);
        }}
        onDragLeave={() => setDraggingOver(false)}
        onDrop={handleDrop}
        className={cn(
          'fluent-card px-4 py-3 flex flex-wrap items-center justify-between gap-3 transition-colors',
          draggingOver && 'border-[var(--fluent-accent)] bg-[var(--fluent-accent-surface)]',
          className,
        )}
      >
        <input
          ref={inputRef}
          type="file"
          multiple
          accept={ACCEPTED_EXTS}
          onChange={handleInputChange}
          className="sr-only"
          aria-label="Browse media files to upload"
        />
        <div className="flex items-center gap-3 min-w-0">
          <div className="h-8 w-8 rounded-[6px] bg-[var(--fluent-accent-surface)] text-[var(--fluent-accent)] flex items-center justify-center shrink-0">
            <Upload className="h-4 w-4" aria-hidden="true" />
          </div>
          <div className="min-w-0">
            <p className="text-[13px] font-medium text-foreground truncate">
              Drop video or audio files here to inspect immediately
            </p>
            <p className="text-[12px] text-muted-foreground truncate">
              Streams directly to /staging/intake in 1 MB chunks
            </p>
          </div>
        </div>
        <button
          type="button"
          disabled={uploading}
          onClick={() => inputRef.current?.click()}
          className="fluent-btn-secondary h-[32px] px-3 text-[12px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-50"
        >
          <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
          <span>{uploading ? 'Uploading…' : 'Browse Files'}</span>
        </button>

        {uploading && progress && (
          <div className="w-full space-y-1 pt-1">
            <div className="flex items-center justify-between text-[11px] text-muted-foreground">
              <span className="truncate max-w-[65%] text-foreground font-medium">
                {progress.filename} ({progress.fileIndex}/{progress.totalFiles})
              </span>
              <span className="fluent-tabular">
                {progress.percent.toFixed(0)}% · {progress.mbps.toFixed(1)} MB/s
              </span>
            </div>
            <FluentProgressBar value={progress.percent} />
          </div>
        )}
      </div>
    );
  }

  return (
    <div className={cn('space-y-3', className)}>
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDraggingOver(true);
        }}
        onDragLeave={() => setDraggingOver(false)}
        onDrop={handleDrop}
        className={cn(
          'fluent-card p-6 sm:p-7 border-dashed transition-colors',
          draggingOver
            ? 'border-[var(--fluent-accent)] bg-[var(--fluent-accent-surface)]'
            : 'border-border-strong hover:border-[var(--fluent-accent)]/60',
        )}
      >
        <input
          ref={inputRef}
          type="file"
          multiple
          accept={ACCEPTED_EXTS}
          onChange={handleInputChange}
          className="sr-only"
          aria-label="Select media files to upload"
        />

        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-5">
          <div className="flex items-start gap-4 min-w-0">
            <div className="h-11 w-11 rounded-[8px] bg-[var(--fluent-accent-surface)] border border-[var(--fluent-accent-border)] text-[var(--fluent-accent)] flex items-center justify-center shrink-0">
              <Upload className="h-5 w-5" aria-hidden="true" />
            </div>
            <div className="space-y-1 min-w-0">
              <h2 className="text-[16px] font-semibold text-foreground leading-snug">
                Drop Media Files for Instant Inspection
              </h2>
              <p className="text-[13px] text-muted-foreground">
                Videos open the Roku Stream Planner; audio files open the Quick Tag &amp; Fix drawer.
              </p>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 pt-1 text-[12px] text-muted-foreground">
                <span className="inline-flex items-center gap-1.5">
                  <FileVideo2 className="h-3.5 w-3.5 text-[var(--fluent-accent)]" aria-hidden="true" />
                  <span>MKV · MP4 · MOV · AVI · TS · M4V</span>
                </span>
                <span aria-hidden="true">·</span>
                <span className="inline-flex items-center gap-1.5">
                  <FileAudio2 className="h-3.5 w-3.5 text-[var(--fluent-success)]" aria-hidden="true" />
                  <span>FLAC · MP3 · M4A · DSF · WAV · OGG · OPUS</span>
                </span>
              </div>
            </div>
          </div>

          <button
            type="button"
            disabled={uploading}
            onClick={() => inputRef.current?.click()}
            className="fluent-btn-primary h-[36px] px-4 text-[13px] inline-flex items-center justify-center gap-2 whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-50"
          >
            <FolderOpen className="h-4 w-4" aria-hidden="true" />
            <span>{uploading ? 'Uploading…' : 'Browse Media'}</span>
          </button>
        </div>

        {uploading && progress && (
          <div className="mt-5 pt-4 border-t border-border space-y-2">
            <div className="flex items-center justify-between gap-3 text-[12px]">
              <span className="text-foreground font-medium truncate">
                Streaming {progress.filename}{' '}
                <span className="text-muted-foreground font-normal">
                  ({progress.fileIndex} of {progress.totalFiles})
                </span>
              </span>
              <span className="fluent-tabular text-muted-foreground whitespace-nowrap">
                {progress.percent.toFixed(0)}% · {progress.mbps.toFixed(1)} MB/s
              </span>
            </div>
            <FluentProgressBar value={progress.percent} />
          </div>
        )}
      </div>

      {/* 1-Click Library Action Bar */}
      {(onScanVideos || onScanMusic || onSyncArr || onRunMusicAudit) && (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5">
          {onScanVideos && (
            <button
              type="button"
              onClick={onScanVideos}
              disabled={busyActions?.videoScan}
              className="fluent-btn-secondary h-[40px] px-3.5 text-[13px] font-medium inline-flex items-center justify-center gap-2 whitespace-nowrap cursor-pointer disabled:opacity-50"
            >
              <ScanSearch
                className={cn('h-4 w-4 text-[var(--fluent-accent)]', busyActions?.videoScan && 'animate-spin')}
                aria-hidden="true"
              />
              <span>{busyActions?.videoScan ? 'Scanning Video…' : 'Scan Movies & TV'}</span>
            </button>
          )}
          {onScanMusic && (
            <button
              type="button"
              onClick={onScanMusic}
              disabled={busyActions?.musicScan}
              className="fluent-btn-secondary h-[40px] px-3.5 text-[13px] font-medium inline-flex items-center justify-center gap-2 whitespace-nowrap cursor-pointer disabled:opacity-50"
            >
              <RefreshCw
                className={cn('h-4 w-4 text-[var(--fluent-success)]', busyActions?.musicScan && 'animate-spin')}
                aria-hidden="true"
              />
              <span>{busyActions?.musicScan ? 'Scanning Music…' : 'Scan Music Library'}</span>
            </button>
          )}
          {onSyncArr && (
            <button
              type="button"
              onClick={onSyncArr}
              disabled={busyActions?.arrSync}
              className="fluent-btn-secondary h-[40px] px-3.5 text-[13px] font-medium inline-flex items-center justify-center gap-2 whitespace-nowrap cursor-pointer disabled:opacity-50"
            >
              <RefreshCw
                className={cn('h-4 w-4 text-[var(--fluent-accent)]', busyActions?.arrSync && 'animate-spin')}
                aria-hidden="true"
              />
              <span>{busyActions?.arrSync ? 'Syncing Arr…' : 'Sync Radarr / Sonarr'}</span>
            </button>
          )}
          {onRunMusicAudit && (
            <button
              type="button"
              onClick={onRunMusicAudit}
              disabled={busyActions?.musicAudit}
              className="fluent-btn-secondary h-[40px] px-3.5 text-[13px] font-medium inline-flex items-center justify-center gap-2 whitespace-nowrap cursor-pointer disabled:opacity-50"
            >
              <ShieldCheck
                className={cn('h-4 w-4 text-[var(--fluent-warning)]', busyActions?.musicAudit && 'animate-spin')}
                aria-hidden="true"
              />
              <span>{busyActions?.musicAudit ? 'Auditing…' : 'Run Music Audit'}</span>
            </button>
          )}
        </div>
      )}
    </div>
  );
}

/**
 * Full-viewport Acrylic drag-and-drop overlay whenever the user drags files
 * anywhere over the browser window.
 */
export function GlobalDragOverlay({
  onFilesDropped,
}: {
  onFilesDropped: (files: File[]) => void;
}) {
  const [visible, setVisible] = useState(false);
  const depthRef = useRef(0);

  useEffect(() => {
    const hasFiles = (e: globalThis.DragEvent) =>
      Array.from(e.dataTransfer?.types || []).includes('Files');

    const handleDragEnter = (e: globalThis.DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      depthRef.current += 1;
      setVisible(true);
    };
    const handleDragOver = (e: globalThis.DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
    };
    const handleDragLeave = (e: globalThis.DragEvent) => {
      if (!hasFiles(e)) return;
      depthRef.current = Math.max(0, depthRef.current - 1);
      if (depthRef.current === 0) setVisible(false);
    };
    const handleDrop = (e: globalThis.DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      depthRef.current = 0;
      setVisible(false);
      const files = e.dataTransfer?.files ? Array.from(e.dataTransfer.files) : [];
      if (files.length > 0) {
        onFilesDropped(files);
      }
    };

    window.addEventListener('dragenter', handleDragEnter);
    window.addEventListener('dragover', handleDragOver);
    window.addEventListener('dragleave', handleDragLeave);
    window.addEventListener('drop', handleDrop);
    return () => {
      window.removeEventListener('dragenter', handleDragEnter);
      window.removeEventListener('dragover', handleDragOver);
      window.removeEventListener('dragleave', handleDragLeave);
      window.removeEventListener('drop', handleDrop);
    };
  }, [onFilesDropped]);

  if (!visible) return null;

  return (
    <div
      aria-live="polite"
      className="fixed inset-0 z-50 flex items-center justify-center p-6 bg-black/50 backdrop-blur-md"
    >
      <div className="fluent-acrylic rounded-[12px] border-2 border-dashed border-[var(--fluent-accent)] px-10 py-10 max-w-[460px] w-full text-center space-y-3">
        <div className="mx-auto h-12 w-12 rounded-[10px] bg-[var(--fluent-accent-surface)] text-[var(--fluent-accent)] flex items-center justify-center">
          <Upload className="h-6 w-6" aria-hidden="true" />
        </div>
        <h2 className="text-[18px] font-semibold text-foreground">
          Drop to Inspect in Media Medic
        </h2>
        <p className="text-[13px] text-muted-foreground">
          Release to stream directly to <code className="fluent-tabular">/staging/intake</code> and open the interactive planner.
        </p>
      </div>
    </div>
  );
}
