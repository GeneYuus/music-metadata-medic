import {ChevronDown, ChevronRight} from 'lucide-react';
import type {AlbumBlock, IssueType} from '../lib/api';
import {createSpecularHandlers} from '../lib/specular-fx';
import {
  cn,
  formatBitrate,
  formatFileSize,
  formatTrackIndex,
} from '../lib/utils';

interface AlbumBlockCardProps {
  block: AlbumBlock;
  staggerIndex?: number;
  expanded: boolean;
  onToggle: () => void;
  nested?: boolean;
}

const ISSUE_LABELS: Record<IssueType, string> = {
  split_album: 'Split Album',
  missing_album_artist: 'Missing Album Artist',
  artist_duplicate: 'Duplicate Artist',
};

export function AlbumBlockCard({
  block,
  staggerIndex,
  expanded,
  onToggle,
  nested = false,
}: AlbumBlockCardProps) {
  const specular = createSpecularHandlers<HTMLButtonElement>();
  const hasSplit = block.issue_types.includes('split_album');
  const hasIssues = block.issue_types.length > 0;
  const staggerSlot =
    !nested && staggerIndex !== undefined && staggerIndex >= 0 && staggerIndex < 8
      ? String(staggerIndex)
      : undefined;

  return (
    <article
      data-stagger-slot={staggerSlot}
      className={cn(
        'archival-list-item archival-card archival-tab-transition bg-surface',
        expanded && 'border-border-strong bg-background',
        nested && 'bg-background',
      )}
    >
      {/* Layer 1: Compact archival block header */}
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={expanded}
        aria-label={
          expanded
            ? `Hide tracks for album ${block.album} by ${block.album_artist}`
            : `Inspect tracks for album ${block.album} by ${block.album_artist}`
        }
        {...specular}
        className="archival-specular archival-tab-transition flex w-full items-start justify-between gap-4 px-4 py-3.5 text-left hover:bg-surface-elevated/60 cursor-pointer"
      >
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5">
            <h3 className="text-[15px] font-medium tracking-[-0.01em] text-foreground truncate max-w-full">
              {block.album}
            </h3>
            {block.year && (
              <span className="font-mono text-[12px] tabular-nums text-muted-foreground">
                {block.year}
              </span>
            )}
          </div>

          {/* Unboxed typographic metadata — zero pills */}
          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[12px] text-muted-foreground">
            <span className="text-foreground-secondary">{block.album_artist}</span>
            <span aria-hidden="true">·</span>
            <span className="font-mono tabular-nums">
              {block.track_count} {block.track_count === 1 ? 'track' : 'tracks'}
            </span>
            {block.formats.length > 0 && (
              <>
                <span aria-hidden="true">·</span>
                <span className="font-mono tabular-nums">
                  {block.formats.join(' / ')}
                </span>
              </>
            )}
            <span aria-hidden="true">·</span>
            <span className="font-mono">{block.library_root}</span>
          </div>

          {hasIssues && (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 pt-0.5 text-[12px]">
              {block.issue_types.map((issue) => (
                <span
                  key={issue}
                  className={cn(
                    'font-medium',
                    issue === 'split_album'
                      ? 'text-danger'
                      : 'text-warning',
                  )}
                >
                  {ISSUE_LABELS[issue]}
                </span>
              ))}
            </div>
          )}
        </div>

        <span
          className={cn(
            'mt-0.5 inline-flex items-center gap-1.5 text-[12px] text-muted-foreground whitespace-nowrap shrink-0',
            hasSplit && !expanded && 'text-danger',
          )}
        >
          <span>{expanded ? 'Hide tracks' : 'Inspect'}</span>
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
          )}
        </span>
      </button>

      {/* Layer 2: In-place progressive disclosure (raw paths, Artist vs Album Artist, format/bitrate) */}
      <div
        className="archival-disclosure"
        data-open={expanded ? 'true' : 'false'}
        aria-hidden={!expanded}
      >
        <div className="archival-disclosure-inner">
          <div className="border-t border-border-side bg-background px-4 py-3.5 space-y-3.5">
            {/* Diagnostic summary */}
            <div className="grid grid-cols-1 gap-3 text-[12px] md:grid-cols-2">
              <div className="space-y-1">
                <div className="font-medium text-muted-foreground">
                  Folder Path
                </div>
                <div className="font-mono text-foreground-secondary break-all">
                  {block.folder_path}
                </div>
              </div>
              <div className="space-y-1">
                <div className="font-medium text-muted-foreground">
                  Observed Album Artist Values
                </div>
                <div className="font-mono text-foreground-secondary">
                  {block.distinct_album_artists.join(' · ')}
                </div>
              </div>
            </div>

            {block.issue_reasons.length > 0 && (
              <div className="border-t border-border-side pt-3 space-y-1">
                <div className="text-[12px] font-medium text-muted-foreground">
                  Audit Findings
                </div>
                <ul className="space-y-1 text-[13px] text-foreground-secondary">
                  {block.issue_reasons.map((reason, idx) => (
                    <li key={idx} className="flex items-baseline gap-2">
                      <span
                        aria-hidden="true"
                        className="font-mono text-muted-foreground"
                      >
                        —
                      </span>
                      <span>{reason}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {/* High-density tabular track audit grid */}
            <div className="overflow-x-auto border-t border-border-side pt-2.5">
              <table className="w-full border-collapse text-left text-[12px]">
                <thead>
                  <tr className="border-b border-border-side text-muted-foreground">
                    <th className="py-2 pr-3 font-medium whitespace-nowrap">#</th>
                    <th className="py-2 pr-3 font-medium whitespace-nowrap">Title</th>
                    <th className="py-2 pr-3 font-medium whitespace-nowrap">Artist</th>
                    <th className="py-2 pr-3 font-medium whitespace-nowrap">
                      Album Artist
                    </th>
                    <th className="py-2 pr-3 font-medium text-right whitespace-nowrap">
                      Format / Bitrate
                    </th>
                    <th className="py-2 font-medium whitespace-nowrap">Raw Path</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border/70">
                  {block.tracks.map((track) => {
                    const missingAA = track.issues.includes('missing_album_artist');
                    const differsFromArtist =
                      Boolean(track.artist) &&
                      Boolean(track.album_artist) &&
                      track.artist !== track.album_artist;

                    return (
                      <tr
                        key={track.id}
                        className="align-top hover:bg-surface/80 transition-colors"
                      >
                        <td className="py-2.5 pr-3 font-mono tabular-nums text-muted-foreground whitespace-nowrap">
                          {formatTrackIndex(track.disc_no, track.track_no)}
                        </td>
                        <td className="py-2.5 pr-3 text-foreground font-medium min-w-[140px]">
                          {track.title || '(Untitled)'}
                        </td>
                        <td className="py-2.5 pr-3 text-foreground-secondary min-w-[130px]">
                          {track.artist || (
                            <span className="text-muted-foreground">— blank</span>
                          )}
                        </td>
                        <td className="py-2.5 pr-3 min-w-[140px]">
                          {missingAA ? (
                            <span className="font-medium text-warning">
                              {track.album_artist
                                ? `${track.album_artist} (fallback)`
                                : '— missing'}
                            </span>
                          ) : (
                            <span
                              className={cn(
                                differsFromArtist
                                  ? 'text-foreground font-medium'
                                  : 'text-foreground-secondary',
                              )}
                            >
                              {track.album_artist}
                            </span>
                          )}
                        </td>
                        <td className="py-2.5 pr-3 text-right font-mono tabular-nums text-muted-foreground whitespace-nowrap">
                          <span>{track.format}</span>
                          <span aria-hidden="true"> · </span>
                          <span>{formatBitrate(track.bitrate)}</span>
                          <span aria-hidden="true"> · </span>
                          <span>{formatFileSize(track.file_size)}</span>
                        </td>
                        <td className="py-2.5 font-mono text-[11px] text-muted-foreground break-all min-w-[220px]">
                          {track.path}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </div>
    </article>
  );
}
