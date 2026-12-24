import {cva} from 'class-variance-authority';
import {Check, ChevronDown, ChevronRight, Pencil, RotateCcw, X} from 'lucide-react';
import {AnimatePresence, motion} from 'motion/react';
import {useEffect, useRef, useState} from 'react';
import type {ProposalPatchPayload, ProposalRecord} from '../lib/api';
import {disclosureFadeVariants} from '../lib/motion';
import {createSpecularHandlers} from '../lib/specular-fx';
import {cn} from '../lib/utils';
import {TagDiffTable} from './TagDiffTable';

const actionButtonVariants = cva(
  'inline-flex items-center gap-1.5 border px-3 py-1.5 text-[12px] font-medium transition-colors whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed',
  {
    variants: {
      intent: {
        approve:
          'border-accent bg-accent text-accent-foreground hover:opacity-90',
        secondary:
          'border-border bg-background text-foreground hover:border-border-strong hover:bg-surface-elevated',
        skip: 'border-border bg-transparent text-muted-foreground hover:border-border-strong hover:text-foreground',
        ghost:
          'border-transparent bg-transparent text-muted-foreground hover:text-foreground px-2',
      },
    },
    defaultVariants: {
      intent: 'secondary',
    },
  },
);

const provenanceChipVariants = cva(
  'inline-flex items-center border px-2 py-0.5 text-[11px] font-mono tabular-nums whitespace-nowrap',
  {
    variants: {
      tone: {
        default: 'border-border bg-background text-foreground-secondary',
        batchSafe: 'border-success-border bg-success-surface text-success',
        warning: 'border-warning-border bg-warning-surface text-warning',
      },
    },
    defaultVariants: {
      tone: 'default',
    },
  },
);

const STATUS_LABELS: Record<ProposalRecord['status'], string> = {
  pending: 'Pending review',
  approved: 'Approved',
  edited: 'Edited & approved',
  skipped: 'Skipped',
  applied: 'Applied',
};

interface ProposalCardProps {
  proposal: ProposalRecord;
  focused: boolean;
  expanded: boolean;
  editing: boolean;
  busy: boolean;
  onFocus: () => void;
  onToggleExpand: () => void;
  onToggleEdit: (editing: boolean) => void;
  onApprove: () => void;
  onSkip: () => void;
  onRestorePending: () => void;
  onSaveEdit: (patch: ProposalPatchPayload) => Promise<void>;
}

export function ProposalCard({
  proposal,
  focused,
  expanded,
  editing,
  busy,
  onFocus,
  onToggleExpand,
  onToggleEdit,
  onApprove,
  onSkip,
  onRestorePending,
  onSaveEdit,
}: ProposalCardProps) {
  const cardRef = useRef<HTMLElement | null>(null);
  const specular = createSpecularHandlers<HTMLDivElement>();

  const [editArtist, setEditArtist] = useState(proposal.target_album_artist ?? '');
  const [editAlbum, setEditAlbum] = useState(proposal.target_album ?? '');
  const [editYear, setEditYear] = useState(
    proposal.target_year ? String(proposal.target_year) : '',
  );
  const [saveAlias, setSaveAlias] = useState(
    proposal.kind === 'artist_normalization',
  );
  const [editError, setEditError] = useState<string | null>(null);

  useEffect(() => {
    setEditArtist(proposal.target_album_artist ?? '');
    setEditAlbum(proposal.target_album ?? '');
    setEditYear(proposal.target_year ? String(proposal.target_year) : '');
    setSaveAlias(proposal.kind === 'artist_normalization');
    setEditError(null);
  }, [proposal, editing]);

  useEffect(() => {
    if (focused && cardRef.current) {
      cardRef.current.scrollIntoView({block: 'nearest', behavior: 'auto'});
    }
  }, [focused]);

  async function handleSubmitEdit(e: React.FormEvent) {
    e.preventDefault();
    const cleanedArtist = editArtist.trim();
    const cleanedAlbum = editAlbum.trim();
    const trimmedYear = editYear.trim();

    if (!cleanedArtist) {
      setEditError('Target Album Artist cannot be blank.');
      return;
    }

    let parsedYear: number | undefined;
    let clearYear = false;
    if (trimmedYear === '') {
      if (proposal.target_year !== null) clearYear = true;
    } else {
      const yr = Number(trimmedYear);
      if (!Number.isInteger(yr) || yr < 1000 || yr > 2999) {
        setEditError('Year must be a 4-digit integer between 1000 and 2999.');
        return;
      }
      parsedYear = yr;
    }

    setEditError(null);
    await onSaveEdit({
      status: 'edited',
      target_album_artist: cleanedArtist,
      ...(proposal.kind === 'album_consolidation' || cleanedAlbum
        ? {target_album: cleanedAlbum || undefined}
        : {}),
      ...(parsedYear !== undefined ? {target_year: parsedYear} : {}),
      clear_year: clearYear,
      save_alias: saveAlias,
    });
  }

  const kindLabel =
    proposal.kind === 'artist_normalization'
      ? 'Artist Normalization'
      : 'Album Consolidation';

  return (
    <article
      ref={cardRef}
      tabIndex={0}
      onFocus={onFocus}
      onClick={onFocus}
      aria-label={`Proposal: ${proposal.summary}`}
      data-focused={focused ? 'true' : 'false'}
      className={cn(
        'border bg-surface transition-colors outline-none',
        focused
          ? 'border-focus ring-1 ring-focus'
          : expanded || editing
            ? 'border-border-strong'
            : 'border-border',
      )}
    >
      {/* Layer 1: Single decision summary, quiet hairline provenance chips, immediate triage actions */}
      <div
        {...specular}
        className="archival-specular p-6 space-y-4"
      >
        <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
          <div className="min-w-0 flex-1 space-y-2.5">
            <h3 className="text-[16px] font-medium leading-snug text-foreground">
              {proposal.summary}
            </h3>

            {/* Unboxed typographic metadata line */}
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px] text-muted-foreground">
              <span className="text-foreground-secondary">{kindLabel}</span>
              <span aria-hidden="true">·</span>
              <span className="font-mono tabular-nums">
                {proposal.track_count}{' '}
                {proposal.track_count === 1 ? 'track' : 'tracks'}
              </span>
              {proposal.folder_count > 1 && (
                <>
                  <span aria-hidden="true">·</span>
                  <span className="font-mono tabular-nums">
                    {proposal.folder_count} folders
                  </span>
                </>
              )}
              <span aria-hidden="true">·</span>
              <span className="font-mono tabular-nums">
                {Math.round(proposal.confidence_score)}% confidence
              </span>
              <span aria-hidden="true">·</span>
              <span
                className={cn(
                  'font-medium',
                  proposal.status === 'approved' ||
                    proposal.status === 'edited' ||
                    proposal.status === 'applied'
                    ? 'text-success'
                    : proposal.status === 'skipped'
                      ? 'text-muted-foreground'
                      : 'text-foreground-secondary',
                )}
              >
                {STATUS_LABELS[proposal.status]}
              </span>
            </div>

            {/* Quiet monochrome hairline provenance chips */}
            <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
              {proposal.provenance_chips.map((chip) => (
                <span
                  key={chip}
                  className={provenanceChipVariants({
                    tone:
                      chip.toLowerCase().includes('compilation')
                        ? 'warning'
                        : 'default',
                  })}
                >
                  {chip}
                </span>
              ))}
              {proposal.batch_eligible && proposal.status === 'pending' && (
                <span className={provenanceChipVariants({tone: 'batchSafe'})}>
                  Batch-safe ≥ 95%
                </span>
              )}
            </div>
          </div>

          {/* Primary triage controls */}
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            {proposal.status === 'pending' ? (
              <>
                <button
                  type="button"
                  disabled={busy}
                  onClick={(e) => {
                    e.stopPropagation();
                    onApprove();
                  }}
                  className={actionButtonVariants({intent: 'approve'})}
                >
                  <Check className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Approve</span>
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={(e) => {
                    e.stopPropagation();
                    onToggleEdit(!editing);
                  }}
                  aria-expanded={editing}
                  className={actionButtonVariants({intent: 'secondary'})}
                >
                  <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{editing ? 'Close Edit' : 'Edit'}</span>
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={(e) => {
                    e.stopPropagation();
                    onSkip();
                  }}
                  className={actionButtonVariants({intent: 'skip'})}
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Skip</span>
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  disabled={busy}
                  onClick={(e) => {
                    e.stopPropagation();
                    onToggleEdit(!editing);
                  }}
                  aria-expanded={editing}
                  className={actionButtonVariants({intent: 'secondary'})}
                >
                  <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{editing ? 'Close Edit' : 'Edit'}</span>
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={(e) => {
                    e.stopPropagation();
                    onRestorePending();
                  }}
                  className={actionButtonVariants({intent: 'skip'})}
                >
                  <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Reset</span>
                </button>
              </>
            )}

            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onToggleExpand();
              }}
              aria-expanded={expanded}
              className={actionButtonVariants({intent: 'ghost'})}
            >
              <span>{expanded ? 'Hide diff' : 'Inspect diff'}</span>
              {expanded ? (
                <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              )}
            </button>
          </div>
        </div>

        {/* Inline In-Place Editor (Zero 3rd-Layer Modals) */}
        <AnimatePresence initial={false}>
          {editing && (
            <motion.form
              key="inline-editor"
              variants={disclosureFadeVariants}
              initial="initial"
              animate="animate"
              exit="exit"
              onSubmit={(e) => void handleSubmitEdit(e)}
              onClick={(e) => e.stopPropagation()}
              className="border-t border-border pt-4 space-y-4"
            >
              <div className="grid grid-cols-1 gap-4 md:grid-cols-12">
                <label className="md:col-span-5 block space-y-1">
                  <span className="text-[12px] font-medium text-muted-foreground">
                    Target Album Artist
                  </span>
                  <input
                    type="text"
                    value={editArtist}
                    onChange={(e) => setEditArtist(e.target.value)}
                    placeholder="Canonical Album Artist"
                    className="w-full border border-border bg-background px-3 py-2 text-[13px] text-foreground focus:border-border-strong"
                  />
                </label>

                {proposal.kind === 'album_consolidation' && (
                  <label className="md:col-span-5 block space-y-1">
                    <span className="text-[12px] font-medium text-muted-foreground">
                      Target Album Title
                    </span>
                    <input
                      type="text"
                      value={editAlbum}
                      onChange={(e) => setEditAlbum(e.target.value)}
                      placeholder="Canonical Album Title"
                      className="w-full border border-border bg-background px-3 py-2 text-[13px] text-foreground focus:border-border-strong"
                    />
                  </label>
                )}

                <label
                  className={cn(
                    'block space-y-1',
                    proposal.kind === 'album_consolidation'
                      ? 'md:col-span-2'
                      : 'md:col-span-3',
                  )}
                >
                  <span className="text-[12px] font-medium text-muted-foreground">
                    Release Year
                  </span>
                  <input
                    type="text"
                    inputMode="numeric"
                    value={editYear}
                    onChange={(e) => setEditYear(e.target.value)}
                    placeholder="YYYY"
                    className="w-full border border-border bg-background px-3 py-2 font-mono text-[13px] tabular-nums text-foreground focus:border-border-strong"
                  />
                </label>
              </div>

              {editError && (
                <p role="alert" className="text-[12px] text-danger">
                  {editError}
                </p>
              )}

              <div className="flex flex-wrap items-center justify-between gap-3">
                <label className="inline-flex items-center gap-2 text-[12px] text-foreground-secondary cursor-pointer">
                  <input
                    type="checkbox"
                    checked={saveAlias}
                    onChange={(e) => setSaveAlias(e.target.checked)}
                    className="h-3.5 w-3.5 accent-foreground"
                  />
                  <span>
                    Save observed variants to Canonical Aliases for future scans
                  </span>
                </label>

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onToggleEdit(false)}
                    className={actionButtonVariants({intent: 'skip'})}
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={busy}
                    className={actionButtonVariants({intent: 'approve'})}
                  >
                    Save & Approve Edit
                  </button>
                </div>
              </div>
            </motion.form>
          )}
        </AnimatePresence>
      </div>

      {/* Layer 2: In-Place Track Diff Table & Proposed Target Path */}
      <AnimatePresence initial={false}>
        {expanded && (
          <motion.div
            key="layer-2-diff"
            variants={disclosureFadeVariants}
            initial="initial"
            animate="animate"
            exit="exit"
            onClick={(e) => e.stopPropagation()}
            className="border-t border-border bg-background px-6 py-5 space-y-4"
          >
            {proposal.source_variants.length > 0 && (
              <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-[12px] border-b border-border pb-3">
                <span className="font-medium text-muted-foreground">
                  Observed Variants
                </span>
                <span className="font-mono text-foreground-secondary">
                  {proposal.source_variants.join(' · ')}
                </span>
              </div>
            )}

            <TagDiffTable items={proposal.items} />
          </motion.div>
        )}
      </AnimatePresence>
    </article>
  );
}
