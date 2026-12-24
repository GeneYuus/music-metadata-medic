import {Check, Pencil, Plus, Search, Trash2, X} from 'lucide-react';
import {motion} from 'motion/react';
import {useCallback, useEffect, useState} from 'react';
import {
  createAlias,
  deleteAlias,
  fetchAliases,
  updateAlias,
  type ArtistAliasEntry,
  type CanonicalArtistLedgerRow,
} from '../lib/api';
import {fadeVariants} from '../lib/motion';

export function Aliases() {
  const [rows, setRows] = useState<CanonicalArtistLedgerRow[]>([]);
  const [totalCanonical, setTotalCanonical] = useState(0);
  const [totalAliases, setTotalAliases] = useState(0);
  const [searchQuery, setSearchQuery] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');

  const [newCanonical, setNewCanonical] = useState('');
  const [newAlias, setNewAlias] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const [editingAliasId, setEditingAliasId] = useState<number | null>(null);
  const [editCanonicalVal, setEditCanonicalVal] = useState('');
  const [editAliasVal, setEditAliasVal] = useState('');

  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [noticeMessage, setNoticeMessage] = useState<string | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQuery(searchQuery), 150);
    return () => window.clearTimeout(timer);
  }, [searchQuery]);

  const loadAliases = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetchAliases(debouncedQuery);
      setRows(res.items);
      setTotalCanonical(res.total_canonical);
      setTotalAliases(res.total_aliases);
      setErrorMessage(null);
    } catch (err) {
      setErrorMessage(
        err instanceof Error
          ? err.message
          : 'Unable to load canonical artist aliases',
      );
    } finally {
      setLoading(false);
    }
  }, [debouncedQuery]);

  useEffect(() => {
    void loadAliases();
  }, [loadAliases]);

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    const canon = newCanonical.trim();
    const alias = newAlias.trim();
    if (!canon || !alias) {
      setErrorMessage('Enter both a canonical artist name and a raw variant.');
      return;
    }
    setSubmitting(true);
    setErrorMessage(null);
    try {
      await createAlias(canon, alias, 'user');
      setNewAlias('');
      setNoticeMessage(`Mapped "${alias}" → "${canon}".`);
      await loadAliases();
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : 'Unable to save alias rule',
      );
    } finally {
      setSubmitting(false);
    }
  }

  function startInlineEdit(entry: ArtistAliasEntry) {
    setEditingAliasId(entry.id);
    setEditCanonicalVal(entry.canonical_name);
    setEditAliasVal(entry.alias_name);
    setErrorMessage(null);
  }

  async function handleSaveInlineEdit(aliasId: number) {
    const canon = editCanonicalVal.trim();
    const alias = editAliasVal.trim();
    if (!canon || !alias) {
      setErrorMessage('Canonical name and variant cannot be empty.');
      return;
    }
    setBusyId(aliasId);
    setErrorMessage(null);
    try {
      await updateAlias(aliasId, {canonical_name: canon, alias_name: alias});
      setEditingAliasId(null);
      setNoticeMessage(`Updated alias rule → "${canon}".`);
      await loadAliases();
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : 'Failed to update alias rule',
      );
    } finally {
      setBusyId(null);
    }
  }

  async function handleDelete(entry: ArtistAliasEntry) {
    setBusyId(entry.id);
    setErrorMessage(null);
    try {
      await deleteAlias(entry.id);
      if (editingAliasId === entry.id) setEditingAliasId(null);
      setNoticeMessage(
        `Removed alias "${entry.alias_name}" from ${entry.canonical_name}.`,
      );
      await loadAliases();
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : 'Failed to remove alias rule',
      );
    } finally {
      setBusyId(null);
    }
  }

  return (
    <section aria-label="Canonical artist aliases ledger" className="space-y-5">
      {/* Header & 12-column Inline Creation Form */}
      <div className="archival-card bg-surface px-4 py-4 sm:px-5 sm:py-5 space-y-5">
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12 lg:items-end">
          <div className="lg:col-span-8 space-y-1">
            <h1 className="text-[20px] font-medium tracking-[-0.02em] text-foreground">
              Canonical Artist Aliases
            </h1>
            <p className="max-w-2xl text-[13px] text-muted-foreground">
              Reusable artist mappings persisted in SQLite. Approved triage
              decisions and manual rules auto-resolve known variants across
              future scans.
            </p>
          </div>
          <div className="lg:col-span-4 flex items-center gap-6 lg:justify-end">
            <div>
              <div className="text-[12px] text-muted-foreground">
                Canonical Artists
              </div>
              <div className="font-mono text-[18px] font-medium tabular-nums text-foreground">
                {totalCanonical}
              </div>
            </div>
            <div>
              <div className="text-[12px] text-muted-foreground">
                Mapped Variants
              </div>
              <div className="font-mono text-[18px] font-medium tabular-nums text-foreground">
                {totalAliases}
              </div>
            </div>
          </div>
        </div>

        <form
          onSubmit={(e) => void handleCreate(e)}
          className="grid grid-cols-1 gap-3.5 border-t border-border-side pt-4 md:grid-cols-12 md:items-end"
        >
          <label className="md:col-span-5 block space-y-1">
            <span className="text-[12px] font-medium text-muted-foreground">
              Raw Variant / Observed Tag
            </span>
            <input
              type="text"
              value={newAlias}
              onChange={(e) => setNewAlias(e.target.value)}
              placeholder='e.g. "Beatles, The" or "AC-DC"'
              className="w-full border border-border bg-background px-3 py-2 text-[13px] text-foreground placeholder:text-muted-foreground focus:border-border-strong"
            />
          </label>

          <label className="md:col-span-5 block space-y-1">
            <span className="text-[12px] font-medium text-muted-foreground">
              Canonical Artist Name
            </span>
            <input
              type="text"
              value={newCanonical}
              onChange={(e) => setNewCanonical(e.target.value)}
              placeholder='e.g. "The Beatles" or "AC/DC"'
              className="w-full border border-border bg-background px-3 py-2 text-[13px] text-foreground placeholder:text-muted-foreground focus:border-border-strong"
            />
          </label>

          <div className="md:col-span-2">
            <button
              type="submit"
              disabled={submitting}
              className="inline-flex w-full items-center justify-center gap-1.5 border border-accent bg-accent px-4 py-2 text-[13px] font-medium text-accent-foreground transition-opacity hover:opacity-90 disabled:opacity-50 whitespace-nowrap cursor-pointer"
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{submitting ? 'Saving…' : 'Add Alias'}</span>
            </button>
          </div>
        </form>
      </div>

      {errorMessage && (
        <div
          role="alert"
          className="border border-danger-border bg-danger-surface px-4 py-3 text-[13px] text-danger"
        >
          {errorMessage}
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

      {/* Search Rail */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="relative w-full sm:w-[300px]">
          <Search
            className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground"
            aria-hidden="true"
          />
          <input
            type="search"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search canonical artists or variants…"
            aria-label="Search canonical aliases"
            className="w-full border border-border bg-background py-1.5 pl-8 pr-3 text-[12px] text-foreground placeholder:text-muted-foreground focus:border-border-strong"
          />
        </div>

        <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
          {totalCanonical} canonical · {totalAliases} variants
        </span>
      </div>

      {/* Archival 12-Column Ledger */}
      {loading ? (
        <div className="space-y-2" aria-busy="true">
          {Array.from({length: 4}).map((_, idx) => (
            <div key={idx} className="archival-card h-[64px] bg-surface" />
          ))}
        </div>
      ) : rows.length === 0 ? (
        <div className="archival-card bg-surface px-6 py-10 text-center space-y-2">
          <p className="text-[15px] font-medium text-foreground">
            {debouncedQuery
              ? 'No alias rules match your search'
              : 'No canonical artist aliases saved yet'}
          </p>
          <p className="mx-auto max-w-md text-[13px] text-muted-foreground">
            {debouncedQuery
              ? 'Clear the search filter to view all saved alias mappings.'
              : 'Add a rule above, or approve artist normalization proposals in the Triage Queue to populate this ledger automatically.'}
          </p>
        </div>
      ) : (
        <motion.div
          key={`aliases-${debouncedQuery}`}
          variants={fadeVariants}
          initial="initial"
          animate="animate"
          className="archival-card bg-background divide-y divide-border-side"
        >
          {/* Column Header */}
          <div className="hidden md:grid md:grid-cols-12 gap-4 bg-surface px-5 py-2.5 text-[12px] font-medium text-muted-foreground">
            <div className="col-span-4">Canonical Artist</div>
            <div className="col-span-6">Mapped Raw Variants</div>
            <div className="col-span-2 text-right">Variants</div>
          </div>

          {rows.map((group) => (
            <div
              key={group.canonical_artist_id}
              className="grid grid-cols-1 gap-4 px-5 py-4 md:grid-cols-12 md:items-start"
            >
              <div className="md:col-span-4 space-y-1">
                <div className="text-[15px] font-medium text-foreground">
                  {group.canonical_name}
                </div>
                <div className="font-mono text-[11px] text-muted-foreground">
                  key: {group.normalized_key}
                </div>
              </div>

              <div className="md:col-span-6 space-y-2">
                {group.aliases.map((entry) => {
                  const isEditing = editingAliasId === entry.id;
                  const isBusy = busyId === entry.id;

                  if (isEditing) {
                    return (
                      <div
                        key={entry.id}
                        className="flex flex-wrap items-center gap-2 border border-border-strong bg-surface p-2.5"
                      >
                        <input
                          type="text"
                          value={editAliasVal}
                          onChange={(e) => setEditAliasVal(e.target.value)}
                          aria-label="Edit raw alias variant"
                          className="min-w-[140px] flex-1 border border-border bg-background px-2.5 py-1 text-[12px] text-foreground"
                        />
                        <span className="text-[11px] text-muted-foreground">
                          →
                        </span>
                        <input
                          type="text"
                          value={editCanonicalVal}
                          onChange={(e) => setEditCanonicalVal(e.target.value)}
                          aria-label="Edit canonical artist name"
                          className="min-w-[140px] flex-1 border border-border bg-background px-2.5 py-1 text-[12px] text-foreground"
                        />
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void handleSaveInlineEdit(entry.id)}
                          aria-label="Save alias edit"
                          className="inline-flex items-center gap-1 border border-accent bg-accent px-2.5 py-1 text-[11px] font-medium text-accent-foreground cursor-pointer"
                        >
                          <Check className="h-3 w-3" aria-hidden="true" />
                          <span>Save</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => setEditingAliasId(null)}
                          aria-label="Cancel alias edit"
                          className="inline-flex items-center border border-border px-2 py-1 text-[11px] text-muted-foreground hover:text-foreground cursor-pointer"
                        >
                          <X className="h-3 w-3" aria-hidden="true" />
                        </button>
                      </div>
                    );
                  }

                  return (
                    <div
                      key={entry.id}
                      className="flex items-center justify-between gap-3 border-b border-border/60 pb-2 last:border-b-0 last:pb-0"
                    >
                      <div className="min-w-0 flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-[13px]">
                        <span className="font-mono text-foreground-secondary break-all">
                          {entry.alias_name}
                        </span>
                        <span className="text-[11px] text-muted-foreground">
                          · {entry.source}
                        </span>
                      </div>

                      <div className="flex items-center gap-1.5 shrink-0">
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => startInlineEdit(entry)}
                          aria-label={`Edit alias ${entry.alias_name}`}
                          className="inline-flex items-center gap-1 border border-border px-2 py-1 text-[11px] text-foreground-secondary hover:border-border-strong hover:text-foreground cursor-pointer"
                        >
                          <Pencil className="h-3 w-3" aria-hidden="true" />
                          <span>Edit</span>
                        </button>
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void handleDelete(entry)}
                          aria-label={`Delete alias ${entry.alias_name}`}
                          className="inline-flex items-center gap-1 border border-border px-2 py-1 text-[11px] text-muted-foreground hover:border-danger-border hover:text-danger cursor-pointer"
                        >
                          <Trash2 className="h-3 w-3" aria-hidden="true" />
                          <span>Remove</span>
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>

              <div className="md:col-span-2 flex items-center justify-between md:justify-end">
                <span className="text-[11px] text-muted-foreground md:hidden">
                  Variants
                </span>
                <span className="font-mono text-[13px] tabular-nums text-foreground-secondary">
                  {group.variant_count}
                </span>
              </div>
            </div>
          ))}
        </motion.div>
      )}
    </section>
  );
}
