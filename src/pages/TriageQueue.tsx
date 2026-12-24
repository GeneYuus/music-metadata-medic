import {CheckCheck, RefreshCw, Search} from 'lucide-react';
import {useCallback, useEffect, useMemo, useState} from 'react';
import {ProposalCard} from '../components/ProposalCard';
import {useTriageShortcuts} from '../hooks/useTriageShortcuts';
import {
  batchApproveProposals,
  fetchProposals,
  generateProposals,
  patchProposal,
  type AuditSummary,
  type ProposalCounts,
  type ProposalKindFilter,
  type ProposalPatchPayload,
  type ProposalRecord,
  type ProposalStatusFilter,
} from '../lib/api';
import {cn} from '../lib/utils';

interface TriageQueueProps {
  summary: AuditSummary | null;
  onTriggerScan: () => void;
  onCountsChange?: (counts: ProposalCounts) => void;
}

const STATUS_TABS: Array<{id: ProposalStatusFilter; label: string}> = [
  {id: 'pending', label: 'Pending'},
  {id: 'approved', label: 'Approved'},
  {id: 'edited', label: 'Edited'},
  {id: 'skipped', label: 'Skipped'},
  {id: 'all', label: 'All'},
];

const KIND_TABS: Array<{id: ProposalKindFilter; label: string}> = [
  {id: 'all', label: 'All Proposals'},
  {id: 'artist_normalization', label: 'Artist Normalization'},
  {id: 'album_consolidation', label: 'Album Consolidation'},
];

export function TriageQueue({
  summary,
  onTriggerScan,
  onCountsChange,
}: TriageQueueProps) {
  const [statusFilter, setStatusFilter] =
    useState<ProposalStatusFilter>('pending');
  const [kindFilter, setKindFilter] = useState<ProposalKindFilter>('all');
  const [searchQuery, setSearchQuery] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');

  // Opt-in generation controls (Confirmed Decision 1: opt-in toggle)
  const [useMusicBrainz, setUseMusicBrainz] = useState(false);
  const [useAcoustID, setUseAcoustID] = useState(false);
  const [similarityThreshold, setSimilarityThreshold] = useState<number>(90);

  const [proposals, setProposals] = useState<ProposalRecord[]>([]);
  const [counts, setCounts] = useState<ProposalCounts>({
    all: 0,
    pending: 0,
    approved: 0,
    edited: 0,
    skipped: 0,
    batch_eligible_pending: 0,
  });

  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [batchBusy, setBatchBusy] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [noticeMessage, setNoticeMessage] = useState<string | null>(null);

  const [focusedIndex, setFocusedIndex] = useState<number>(0);
  const [expandedIds, setExpandedIds] = useState<Set<number>>(() => new Set());
  const [editingId, setEditingId] = useState<number | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQuery(searchQuery), 150);
    return () => window.clearTimeout(timer);
  }, [searchQuery]);

  const loadQueue = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetchProposals(statusFilter, kindFilter, debouncedQuery);
      setProposals(res.items);
      setCounts(res.counts);
      onCountsChange?.(res.counts);
      setFocusedIndex((prev) =>
        res.items.length === 0 ? 0 : Math.min(prev, res.items.length - 1),
      );
      setErrorMessage(null);
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : 'Unable to load triage proposals',
      );
    } finally {
      setLoading(false);
    }
  }, [statusFilter, kindFilter, debouncedQuery, onCountsChange]);

  useEffect(() => {
    void loadQueue();
  }, [loadQueue]);

  const visibleBatchEligibleIds = useMemo(
    () =>
      proposals
        .filter(
          (p) =>
            p.status === 'pending' &&
            p.batch_eligible &&
            p.confidence_score >= 95,
        )
        .map((p) => p.id),
    [proposals],
  );

  const handleGenerate = useCallback(async () => {
    setGenerating(true);
    setErrorMessage(null);
    setNoticeMessage(null);
    try {
      const res = await generateProposals({
        similarity_threshold: similarityThreshold,
        use_musicbrainz: useMusicBrainz,
        use_acoustid: useAcoustID,
        preserve_reviewed: true,
      });
      setCounts(res.counts);
      onCountsChange?.(res.counts);
      const enrichSummary = res.external_enrichment_used
        ? ` · ${res.musicbrainz_enriched_count} MusicBrainz / ${res.acoustid_enriched_count} AcoustID enriched`
        : '';
      setNoticeMessage(
        `Generated ${res.generated_count} proposal${res.generated_count === 1 ? '' : 's'} (${res.artist_proposals_count} artist, ${res.album_proposals_count} album)${enrichSummary}.`,
      );
      await loadQueue();
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : 'Failed to generate proposals',
      );
    } finally {
      setGenerating(false);
    }
  }, [
    similarityThreshold,
    useMusicBrainz,
    useAcoustID,
    onCountsChange,
    loadQueue,
  ]);

  const applyProposalPatch = useCallback(
    async (
      proposalId: number,
      payload: ProposalPatchPayload,
      feedbackText?: string,
    ) => {
      setBusyId(proposalId);
      setErrorMessage(null);
      try {
        await patchProposal(proposalId, payload);
        if (editingId === proposalId) setEditingId(null);
        if (feedbackText) setNoticeMessage(feedbackText);
        await loadQueue();
      } catch (err) {
        setErrorMessage(
          err instanceof Error ? err.message : 'Failed to update proposal',
        );
      } finally {
        setBusyId(null);
      }
    },
    [editingId, loadQueue],
  );

  const handleBatchApprove = useCallback(async () => {
    if (visibleBatchEligibleIds.length === 0 || batchBusy) return;
    setBatchBusy(true);
    setErrorMessage(null);
    try {
      const res = await batchApproveProposals(visibleBatchEligibleIds, 95);
      setCounts(res.counts);
      onCountsChange?.(res.counts);
      setNoticeMessage(
        `Batch-approved ${res.approved_count} high-confidence mechanical proposal${res.approved_count === 1 ? '' : 's'} (≥ 95%).`,
      );
      await loadQueue();
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : 'Batch approval failed',
      );
    } finally {
      setBatchBusy(false);
    }
  }, [visibleBatchEligibleIds, batchBusy, onCountsChange, loadQueue]);

  const toggleExpand = useCallback((id: number) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  const activeProposal = proposals[focusedIndex] ?? null;

  useTriageShortcuts({
    itemCount: proposals.length,
    editingActive: editingId !== null,
    canMutateActive:
      Boolean(activeProposal && activeProposal.status === 'pending') &&
      busyId === null &&
      !batchBusy,
    canBatchApprove: visibleBatchEligibleIds.length > 0 && !batchBusy,
    onNext: useCallback(() => {
      setFocusedIndex((prev) => Math.min(proposals.length - 1, prev + 1));
    }, [proposals.length]),
    onPrev: useCallback(() => {
      setFocusedIndex((prev) => Math.max(0, prev - 1));
    }, []),
    onExpand: useCallback(() => {
      const current = proposals[focusedIndex];
      if (current) toggleExpand(current.id);
    }, [proposals, focusedIndex, toggleExpand]),
    onApprove: useCallback(() => {
      const current = proposals[focusedIndex];
      if (current && current.status === 'pending' && busyId === null) {
        void applyProposalPatch(
          current.id,
          {status: 'approved', save_alias: true},
          `Approved: ${current.summary}`,
        );
      }
    }, [proposals, focusedIndex, busyId, applyProposalPatch]),
    onSkip: useCallback(() => {
      const current = proposals[focusedIndex];
      if (current && current.status === 'pending' && busyId === null) {
        void applyProposalPatch(
          current.id,
          {status: 'skipped'},
          `Skipped: ${current.summary}`,
        );
      }
    }, [proposals, focusedIndex, busyId, applyProposalPatch]),
    onBatchApprove: useCallback(() => {
      void handleBatchApprove();
    }, [handleBatchApprove]),
    onCloseEdit: useCallback(() => {
      setEditingId(null);
    }, []),
  });

  const hasScannedLibrary = (summary?.total_tracks ?? 0) > 0;

  return (
    <section aria-label="Normalization triage queue" className="space-y-5">
      {/* Archival Header & Proposal Generation Controls */}
      <div className="archival-card bg-surface px-4 py-4 sm:px-5 sm:py-4 space-y-4">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
          <div className="space-y-1">
            <h1 className="text-[20px] font-medium tracking-[-0.02em] text-foreground">
              Dry-Run Triage Queue
            </h1>
            <p className="max-w-2xl text-[13px] text-muted-foreground">
              Review normalized Album Artist mappings and album consolidations
              before any audio file is ever written. Decisions persist in SQLite
              ready for Pass 3 execution.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <button
              type="button"
              disabled={generating || !hasScannedLibrary}
              aria-label="Generate normalization proposals from scanned library"
              onClick={() => void handleGenerate()}
              className={cn(
                'archival-tab-transition inline-flex items-center gap-2 border px-3.5 py-1.5 text-[13px] font-medium whitespace-nowrap shrink-0 cursor-pointer',
                'border-accent bg-accent text-accent-foreground hover:opacity-90 disabled:opacity-50 disabled:cursor-not-allowed',
              )}
            >
              <RefreshCw
                className={cn('h-3.5 w-3.5', generating && 'animate-spin')}
                aria-hidden="true"
              />
              <span>
                {generating ? 'Generating…' : 'Generate Proposals'}
              </span>
            </button>
          </div>
        </div>

        {/* Compact inline keyboard shortcut legend in Triage header */}
        <div
          aria-label="Keyboard triage shortcuts"
          className="flex flex-wrap items-center justify-between gap-x-5 gap-y-1.5 border-t border-border-side pt-3 text-[12px] text-muted-foreground"
        >
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span>
              <kbd className="font-mono font-medium text-foreground">J</kbd>
              {' / '}
              <kbd className="font-mono font-medium text-foreground">K</kbd> Navigate
            </span>
            <span aria-hidden="true">·</span>
            <span>
              <kbd className="font-mono font-medium text-foreground">E</kbd> Diff
            </span>
            <span aria-hidden="true">·</span>
            <span>
              <kbd className="font-mono font-medium text-foreground">A</kbd> Approve
            </span>
            <span aria-hidden="true">·</span>
            <span>
              <kbd className="font-mono font-medium text-foreground">S</kbd> Skip
            </span>
            <span aria-hidden="true">·</span>
            <span>
              <kbd className="font-mono font-medium text-foreground">Shift+A</kbd> Batch ≥ 95%
            </span>
            <span aria-hidden="true">·</span>
            <span>
              <kbd className="font-mono font-medium text-foreground">Esc</kbd> Close Edit
            </span>
          </div>
          <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
            {editingId !== null
              ? 'Shortcuts paused while editing'
              : 'Dry run — zero audio files modified'}
          </span>
        </div>

        {/* Opt-in enrichment & threshold bar */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border-side pt-3.5 text-[12px]">
          <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
            <label className="inline-flex items-center gap-2 text-foreground-secondary cursor-pointer">
              <input
                type="checkbox"
                checked={useMusicBrainz}
                onChange={(e) => setUseMusicBrainz(e.target.checked)}
                className="h-3.5 w-3.5 accent-foreground"
              />
              <span className="tabular-nums">
                Enrich low-confidence releases via MusicBrainz (≤ 1 req/s)
              </span>
            </label>

            <label className="inline-flex items-center gap-2 text-foreground-secondary cursor-pointer">
              <input
                type="checkbox"
                checked={useAcoustID}
                onChange={(e) => setUseAcoustID(e.target.checked)}
                className="h-3.5 w-3.5 accent-foreground"
              />
              <span>AcoustID (fpcalc) fallback for untagged files</span>
            </label>
          </div>

          <label className="inline-flex items-center gap-2 text-muted-foreground whitespace-nowrap">
            <span>Fuzzy threshold</span>
            <select
              aria-label="Fuzzy clustering threshold"
              value={similarityThreshold}
              onChange={(e) => setSimilarityThreshold(Number(e.target.value))}
              className="border border-border-side bg-background px-2 py-1 font-mono text-[12px] tabular-nums text-foreground cursor-pointer"
            >
              <option value={85}>85%</option>
              <option value={90}>90% (default)</option>
              <option value={95}>95%</option>
            </select>
          </label>
        </div>

        {/* Ledger summary counters — unboxed archival hairline grid */}
        <div className="grid grid-cols-2 gap-4 border-t border-border-side pt-3.5 sm:grid-cols-5">
          <div>
            <div className="text-[12px] text-muted-foreground">Pending</div>
            <div className="font-mono text-[18px] font-medium tabular-nums text-foreground">
              {counts.pending}
            </div>
          </div>
          <div>
            <div className="text-[12px] text-muted-foreground">Approved</div>
            <div className="font-mono text-[18px] font-medium tabular-nums text-success">
              {counts.approved}
            </div>
          </div>
          <div>
            <div className="text-[12px] text-muted-foreground">Edited</div>
            <div className="font-mono text-[18px] font-medium tabular-nums text-foreground">
              {counts.edited}
            </div>
          </div>
          <div>
            <div className="text-[12px] text-muted-foreground">Skipped</div>
            <div className="font-mono text-[18px] font-medium tabular-nums text-muted-foreground">
              {counts.skipped}
            </div>
          </div>
          <div>
            <div className="text-[12px] tabular-nums text-muted-foreground">
              Batch-Safe (≥ 95%)
            </div>
            <div className="font-mono text-[18px] font-medium tabular-nums text-foreground">
              {counts.batch_eligible_pending}
            </div>
          </div>
        </div>
      </div>

      {/* Feedback & Error Banners */}
      {errorMessage && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 border border-danger-border bg-danger-surface px-4 py-3 text-[13px] text-danger"
        >
          <span>{errorMessage}</span>
          <button
            type="button"
            onClick={() => void loadQueue()}
            className="border border-danger-border px-3 py-1 text-[12px] font-medium hover:bg-background cursor-pointer"
          >
            Retry
          </button>
        </div>
      )}

      {noticeMessage && !errorMessage && (
        <div
          role="status"
          aria-live="polite"
          className="flex items-center justify-between gap-3 border border-border bg-surface px-4 py-2.5 text-[12px] text-foreground-secondary"
        >
          <span>{noticeMessage}</span>
          <button
            type="button"
            onClick={() => setNoticeMessage(null)}
            className="text-muted-foreground hover:text-foreground cursor-pointer"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Filter Toolbar + Batch Approve High-Confidence Control */}
      <div className="flex flex-col gap-3 border-b border-border-side pb-3.5">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          {/* Status Filter Tabs */}
          <div
            role="tablist"
            aria-label="Proposal status filter"
            className="flex flex-wrap items-center gap-1"
          >
            {STATUS_TABS.map((tab) => {
              const count = counts[tab.id];
              const active = statusFilter === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setStatusFilter(tab.id)}
                  className={cn(
                    'archival-tab-transition inline-flex items-baseline gap-1.5 border px-3 py-1.5 text-[12px] whitespace-nowrap shrink-0 cursor-pointer',
                    active
                      ? 'border-accent bg-accent text-accent-foreground font-medium'
                      : 'border-border-side bg-surface text-foreground-secondary hover:border-border-strong hover:text-foreground',
                  )}
                >
                  <span>{tab.label}</span>
                  <span
                    className={cn(
                      'font-mono text-[11px] tabular-nums',
                      active ? 'opacity-80' : 'text-muted-foreground',
                    )}
                  >
                    {count}
                  </span>
                </button>
              );
            })}
          </div>

          {/* Search & Batch Approve */}
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative flex-1 sm:w-[240px] sm:flex-none">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground"
                aria-hidden="true"
              />
              <input
                type="search"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Filter proposals or paths…"
                aria-label="Filter proposals"
                className="w-full border border-border-side bg-background py-1.5 pl-8 pr-3 text-[12px] text-foreground placeholder:text-muted-foreground focus:border-border-strong"
              />
            </div>

            {visibleBatchEligibleIds.length > 0 && (
              <button
                type="button"
                disabled={batchBusy}
                onClick={() => void handleBatchApprove()}
                className="inline-flex items-center gap-1.5 border border-success-border bg-success-surface px-3 py-1.5 text-[12px] font-medium text-success transition-colors hover:opacity-90 whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-50"
              >
                <CheckCheck className="h-3.5 w-3.5" aria-hidden="true" />
                <span>
                  Batch Approve{' '}
                  <span className="font-mono tabular-nums">
                    ({visibleBatchEligibleIds.length})
                  </span>
                </span>
              </button>
            )}
          </div>
        </div>

        {/* Kind Filter Sub-Row */}
        <div className="flex flex-wrap items-center justify-between gap-3 text-[12px]">
          <div className="flex flex-wrap items-center gap-4">
            {KIND_TABS.map((k) => {
              const active = kindFilter === k.id;
              return (
                <button
                  key={k.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setKindFilter(k.id)}
                  className={cn(
                    'archival-tab-transition py-0.5 border-b whitespace-nowrap shrink-0 cursor-pointer',
                    active
                      ? 'border-foreground font-medium text-foreground'
                      : 'border-transparent text-muted-foreground hover:text-foreground',
                  )}
                >
                  {k.label}
                </button>
              );
            })}
          </div>

          <div className="font-mono text-[12px] tabular-nums text-muted-foreground">
            {proposals.length}{' '}
            {proposals.length === 1 ? 'proposal' : 'proposals'} shown
          </div>
        </div>
      </div>

      {/* Main Proposal List */}
      {loading ? (
        <div className="space-y-2.5" aria-busy="true">
          {Array.from({length: 3}).map((_, idx) => (
            <div
              key={idx}
              className="archival-card h-[108px] bg-surface"
            />
          ))}
        </div>
      ) : !hasScannedLibrary && counts.all === 0 ? (
        <div className="archival-card bg-surface px-6 py-10 text-center space-y-3.5">
          <div className="space-y-1">
            <p className="text-[15px] font-medium text-foreground">
              No scanned library tracks indexed yet
            </p>
            <p className="mx-auto max-w-md text-[13px] text-muted-foreground">
              Run a read-only library scan first so music-curator can analyze
              your tags and generate normalization proposals.
            </p>
          </div>
          <button
            type="button"
            onClick={onTriggerScan}
            className="border border-accent bg-accent px-4 py-1.5 text-[13px] font-medium text-accent-foreground hover:opacity-90 cursor-pointer"
          >
            Scan Library
          </button>
        </div>
      ) : proposals.length === 0 ? (
        <div className="archival-card bg-surface px-6 py-10 text-center space-y-3.5">
          <div className="space-y-1">
            <p className="text-[15px] font-medium text-foreground">
              {counts.all === 0
                ? 'Ready to generate normalization proposals'
                : statusFilter === 'pending' && counts.pending === 0
                  ? 'All pending proposals have been triaged'
                  : 'No proposals match the current filter'}
            </p>
            <p className="mx-auto max-w-md text-[13px] tabular-nums text-muted-foreground">
              {counts.all === 0
                ? 'Run the normalization engine against your indexed tracks to cluster duplicate artists and consolidate split albums.'
                : statusFilter === 'pending' && counts.pending === 0
                  ? `${counts.approved + counts.edited} approved or edited decisions are persisted in SQLite, ready for Pass 3.`
                  : 'Try switching status tabs or clearing the search query.'}
            </p>
          </div>
          <div className="flex flex-wrap items-center justify-center gap-2">
            {counts.all === 0 ? (
              <button
                type="button"
                disabled={generating}
                onClick={() => void handleGenerate()}
                className="border border-accent bg-accent px-4 py-1.5 text-[13px] font-medium text-accent-foreground hover:opacity-90 cursor-pointer"
              >
                Generate Proposals
              </button>
            ) : (
              <button
                type="button"
                onClick={() => {
                  setStatusFilter('all');
                  setKindFilter('all');
                  setSearchQuery('');
                }}
                className="border border-border-side bg-background px-3.5 py-1.5 text-[12px] text-foreground hover:border-border-strong cursor-pointer"
              >
                Show all proposals
              </button>
            )}
          </div>
        </div>
      ) : (
        <div
          key={`queue-${statusFilter}-${kindFilter}-${debouncedQuery}`}
          className="space-y-2.5"
        >
          {proposals.map((proposal, index) => (
            <ProposalCard
              key={proposal.id}
              proposal={proposal}
              staggerIndex={index < 8 ? index : undefined}
              focused={index === focusedIndex}
              expanded={expandedIds.has(proposal.id)}
              editing={editingId === proposal.id}
              busy={busyId === proposal.id || batchBusy}
              onFocus={() => setFocusedIndex(index)}
              onToggleExpand={() => toggleExpand(proposal.id)}
              onToggleEdit={(open) => setEditingId(open ? proposal.id : null)}
              onApprove={() =>
                void applyProposalPatch(
                  proposal.id,
                  {status: 'approved', save_alias: true},
                  `Approved: ${proposal.summary}`,
                )
              }
              onSkip={() =>
                void applyProposalPatch(
                  proposal.id,
                  {status: 'skipped'},
                  `Skipped: ${proposal.summary}`,
                )
              }
              onRestorePending={() =>
                void applyProposalPatch(
                  proposal.id,
                  {status: 'pending'},
                  `Restored to pending: ${proposal.summary}`,
                )
              }
              onSaveEdit={async (patch) => {
                await applyProposalPatch(
                  proposal.id,
                  patch,
                  `Saved edit for ${patch.target_album_artist || proposal.target_album_artist || 'proposal'}`,
                );
              }}
            />
          ))}
        </div>
      )}
    </section>
  );
}
