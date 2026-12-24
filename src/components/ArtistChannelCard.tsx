import {ChevronDown, ChevronRight} from 'lucide-react';
import {AnimatePresence, motion} from 'motion/react';
import type {ArtistChannel, IssueType} from '../lib/api';
import {disclosureFadeVariants} from '../lib/motion';
import {createSpecularHandlers} from '../lib/specular-fx';
import {cn} from '../lib/utils';
import {AlbumBlockCard} from './AlbumBlockCard';

interface ArtistChannelCardProps {
  channel: ArtistChannel;
  expanded: boolean;
  onToggleChannel: () => void;
  expandedAlbums: ReadonlySet<string>;
  onToggleAlbum: (albumKey: string) => void;
}

const CHANNEL_ISSUE_TEXT: Record<IssueType, string> = {
  split_album: 'Split Albums',
  artist_duplicate: 'Duplicate Variants',
  missing_album_artist: 'Missing Album Artist',
};

export function ArtistChannelCard({
  channel,
  expanded,
  onToggleChannel,
  expandedAlbums,
  onToggleAlbum,
}: ArtistChannelCardProps) {
  const specular = createSpecularHandlers<HTMLButtonElement>();

  return (
    <section
      aria-label={`Artist channel ${channel.canonical_display}`}
      className={cn(
        'border border-border bg-background transition-colors',
        expanded && 'border-border-strong',
      )}
    >
      {/* Layer 1: Artist Channel header */}
      <button
        type="button"
        onClick={onToggleChannel}
        aria-expanded={expanded}
        {...specular}
        className="archival-specular flex w-full items-start justify-between gap-4 p-5 text-left transition-colors hover:bg-surface/70 cursor-pointer"
      >
        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h2 className="text-[17px] font-medium tracking-tight text-foreground">
              {channel.canonical_display}
            </h2>
            <span className="font-mono text-[12px] tabular-nums text-muted-foreground">
              {channel.album_count}{' '}
              {channel.album_count === 1 ? 'album' : 'albums'} ·{' '}
              {channel.track_count}{' '}
              {channel.track_count === 1 ? 'track' : 'tracks'}
            </span>
          </div>

          {/* Unboxed variant preview for duplicate artists */}
          {channel.has_duplicate_variants && (
            <div className="text-[12px] text-foreground-secondary">
              <span className="text-muted-foreground">Observed variants: </span>
              <span className="font-mono">
                {channel.raw_variants
                  .slice(0, 4)
                  .map((v) => `${v.name} (${v.track_count})`)
                  .join(' / ')}
                {channel.raw_variants.length > 4
                  ? ` +${channel.raw_variants.length - 4} more`
                  : ''}
              </span>
            </div>
          )}

          {/* Explicit text issue signals */}
          {channel.issue_types.length > 0 && (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px]">
              {channel.issue_types.map((issue) => (
                <span
                  key={issue}
                  className={cn(
                    'font-medium',
                    issue === 'split_album' ? 'text-danger' : 'text-warning',
                  )}
                >
                  {CHANNEL_ISSUE_TEXT[issue]}
                  {issue === 'split_album' && channel.split_album_count > 0
                    ? ` (${channel.split_album_count})`
                    : ''}
                  {issue === 'artist_duplicate' && channel.variant_count > 1
                    ? ` (${channel.variant_count})`
                    : ''}
                  {issue === 'missing_album_artist' &&
                  channel.missing_album_artist_count > 0
                    ? ` (${channel.missing_album_artist_count})`
                    : ''}
                </span>
              ))}
            </div>
          )}
        </div>

        <span className="mt-0.5 inline-flex items-center gap-1.5 text-[12px] text-muted-foreground whitespace-nowrap shrink-0">
          <span>{expanded ? 'Collapse' : 'Open channel'}</span>
          {expanded ? (
            <ChevronDown className="h-4 w-4" aria-hidden="true" />
          ) : (
            <ChevronRight className="h-4 w-4" aria-hidden="true" />
          )}
        </span>
      </button>

      {/* Layer 2: In-place expansion of raw artist variants + album blocks */}
      <AnimatePresence initial={false}>
        {expanded && (
          <motion.div
            key="channel-body"
            variants={disclosureFadeVariants}
            initial="initial"
            animate="animate"
            exit="exit"
            className="border-t border-border bg-surface px-5 py-5 space-y-5"
          >
            {channel.raw_variants.length > 0 && (
              <div className="space-y-2">
                <div className="text-[12px] font-medium text-muted-foreground">
                  Indexed Name Variants ({channel.raw_variants.length})
                </div>
                <div className="grid grid-cols-1 gap-x-6 gap-y-1.5 border-t border-border pt-2.5 sm:grid-cols-2 lg:grid-cols-3">
                  {channel.raw_variants.map((variant) => (
                    <div
                      key={variant.name}
                      className="flex items-baseline justify-between gap-2 text-[12px]"
                    >
                      <span className="font-mono text-foreground truncate">
                        {variant.name}
                      </span>
                      <span className="font-mono tabular-nums text-muted-foreground shrink-0">
                        {variant.track_count}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div className="space-y-2.5">
              <div className="text-[12px] font-medium text-muted-foreground">
                Albums in Channel ({channel.albums.length})
              </div>
              {channel.albums.length === 0 ? (
                <p className="text-[13px] text-muted-foreground">
                  No album blocks directly anchored to this artist variant.
                </p>
              ) : (
                <div className="space-y-2.5">
                  {channel.albums.map((block) => (
                    <AlbumBlockCard
                      key={block.album_key}
                      block={block}
                      nested
                      expanded={expandedAlbums.has(block.album_key)}
                      onToggle={() => onToggleAlbum(block.album_key)}
                    />
                  ))}
                </div>
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </section>
  );
}
