import {ChevronDown, ChevronRight, RefreshCw} from 'lucide-react';
import {useCallback, useEffect, useState} from 'react';
import {
  fetchDiscNormalizationPreview,
  type DiscNormalizationPreviewResponse,
  type DiscResolutionMode,
} from '../lib/api';
import {cn} from '../lib/utils';

interface DiscNormalizerViewProps {
  onTriggerScan: () => void;
}

export function DiscNormalizerView({onTriggerScan}: DiscNormalizerViewProps) {
  const [mode, setMode] = useState<DiscResolutionMode>('TAG_ONLY');
  const [onlyActionable, setOnlyActionable] = useState(true);
  const [data, setData] = useState<DiscNormalizationPreviewResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expandedClusters, setExpandedClusters] = useState<Set<string>>(() => new Set());

  const loadPreview = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetchDiscNormalizationPreview(mode, onlyActionable);
      setData(res);
      setError(null);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Unable to load disc normalization preview',
      );
    } finally {
      setLoading(false);
    }
  }, [mode, onlyActionable]);

  useEffect(() => {
    void loadPreview();
  }, [loadPreview]);

  const toggleCluster = (relPath: string) => {
    setExpandedClusters((prev) => {
      const next = new Set(prev);
      if (next.has(relPath)) next.delete(relPath);
      else next.add(relPath);
      return next;
    });
  };

  const summary = data?.summary;
  const items = data?.items ?? [];

  return (
    <section aria-label="Disc and Box-Set Normalizer Preview" className="space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-end justify-between gap-4 border-b border-border pb-4">
        <div className="space-y-1">
          <h2 className="text-[18px] font-semibold tracking-tight text-foreground">
            Disc &amp; Box-Set Normalizer
          </h2>
          <p className="text-[13px] text-muted-foreground max-w-[74ch]">
            Read-only preview of canonical{' '}
            <code className="font-mono text-[12px] text-foreground-secondary">Disc N</code>{' '}
            subfolder renames, flat multi-disc resolution, duplicate{' '}
            <code className="font-mono text-[12px] text-foreground-secondary">
              (disc_no, track_no)
            </code>{' '}
            alerts, and cluster year unification. Zero-overwrite safety blocks colliding paths.
          </p>
        </div>

        <button
          type="button"
          onClick={() => void loadPreview()}
          disabled={loading}
          className="inline-flex items-center gap-2 border border-border bg-background px-3.5 py-2 text-[12px] font-medium text-foreground hover:border-border-strong transition-colors whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-50"
        >
          <RefreshCw
            className={cn('h-3.5 w-3.5', loading && 'animate-spin')}
            aria-hidden="true"
          />
          <span>Refresh Preview</span>
        </button>
      </div>

      {error && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 border border-danger-border bg-danger-surface px-4 py-2.5 text-[13px] text-danger"
        >
          <span>{error}</span>
          <button
            type="button"
            onClick={() => void loadPreview()}
            className="border border-danger-border px-3 py-1 text-[12px] font-medium hover:bg-background cursor-pointer"
          >
            Retry
          </button>
        </div>
      )}

      {/* KPI Strip */}
      <div className="archival-card grid grid-cols-2 bg-surface sm:grid-cols-5 divide-y sm:divide-y-0 sm:divide-x divide-border-side">
        <div className="px-4 py-3 space-y-0.5">
          <p className="text-[12px] text-muted-foreground">Clusters Analyzed</p>
          <p className="font-mono text-[18px] font-medium tabular-nums text-foreground">
            {(summary?.clusters_analyzed ?? 0).toLocaleString()}
          </p>
          <p className="text-[11px] text-muted-foreground">
            {(summary?.actionable_clusters ?? 0).toLocaleString()} actionable
          </p>
        </div>

        <div className="px-4 py-3 space-y-0.5">
          <p className="text-[12px] text-muted-foreground">Legacy Disc Renames</p>
          <p className="font-mono text-[18px] font-medium tabular-nums text-foreground">
            {(summary?.legacy_disc_renames ?? 0).toLocaleString()}
          </p>
          <p className="text-[11px] text-muted-foreground">CD / Disk / Plate → Disc N</p>
        </div>

        <div className="px-4 py-3 space-y-0.5">
          <p className="text-[12px] text-muted-foreground">Flat Multi-Disc</p>
          <p className="font-mono text-[18px] font-medium tabular-nums text-foreground">
            {(summary?.flat_multi_disc_clusters ?? 0).toLocaleString()}
          </p>
          <p className="text-[11px] text-muted-foreground">
            Mode: {mode === 'TAG_ONLY' ? 'Tag Only' : 'Materialize Discs'}
          </p>
        </div>

        <div className="px-4 py-3 space-y-0.5">
          <p className="text-[12px] text-muted-foreground">Duplicate Pairs</p>
          <p
            className={cn(
              'font-mono text-[18px] font-medium tabular-nums',
              (summary?.duplicate_pair_clusters ?? 0) > 0
                ? 'text-warning'
                : 'text-foreground',
            )}
          >
            {(summary?.duplicate_pair_clusters ?? 0).toLocaleString()}
          </p>
          <p className="text-[11px] text-muted-foreground">Duplicate (disc, track)</p>
        </div>

        <div className="px-4 py-3 space-y-0.5 col-span-2 sm:col-span-1">
          <p className="text-[12px] text-muted-foreground">Collision Warnings</p>
          <p
            className={cn(
              'font-mono text-[18px] font-medium tabular-nums',
              (summary?.collision_warnings ?? 0) > 0 ? 'text-danger' : 'text-success',
            )}
          >
            {(summary?.collision_warnings ?? 0).toLocaleString()}
          </p>
          <p className="text-[11px] text-muted-foreground">Zero-overwrite guard</p>
        </div>
      </div>

      {/* Mode Switcher Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div
          role="tablist"
          aria-label="Flat multi-disc resolution mode"
          className="inline-flex items-center border border-border-side bg-surface p-0.5 gap-0.5"
        >
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'TAG_ONLY'}
            onClick={() => setMode('TAG_ONLY')}
            className={cn(
              'archival-tab-transition px-3 py-1.5 text-[12px] whitespace-nowrap cursor-pointer',
              mode === 'TAG_ONLY'
                ? 'bg-background font-medium text-foreground'
                : 'text-muted-foreground hover:text-foreground',
            )}
          >
            Tag Only (Default)
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'MATERIALIZE_DISCS'}
            onClick={() => setMode('MATERIALIZE_DISCS')}
            className={cn(
              'archival-tab-transition px-3 py-1.5 text-[12px] whitespace-nowrap cursor-pointer',
              mode === 'MATERIALIZE_DISCS'
                ? 'bg-background font-medium text-foreground'
                : 'text-muted-foreground hover:text-foreground',
            )}
          >
            Materialize Discs (Opt-In Preview)
          </button>
        </div>

        <div
          role="tablist"
          aria-label="Cluster visibility filter"
          className="inline-flex items-center border border-border-side bg-surface p-0.5 gap-0.5"
        >
          <button
            type="button"
            role="tab"
            aria-selected={onlyActionable}
            onClick={() => setOnlyActionable(true)}
            className={cn(
              'archival-tab-transition px-2.5 py-1.5 text-[12px] whitespace-nowrap cursor-pointer',
              onlyActionable
                ? 'bg-background font-medium text-foreground'
                : 'text-muted-foreground hover:text-foreground',
            )}
          >
            Actionable Only
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={!onlyActionable}
            onClick={() => setOnlyActionable(false)}
            className={cn(
              'archival-tab-transition px-2.5 py-1.5 text-[12px] whitespace-nowrap cursor-pointer',
              !onlyActionable
                ? 'bg-background font-medium text-foreground'
                : 'text-muted-foreground hover:text-foreground',
            )}
          >
            All Clusters
          </button>
        </div>
      </div>

      {/* Clusters Table / Empty / Loading */}
      {loading ? (
        <div className="space-y-2" aria-busy="true">
          {Array.from({length: 4}).map((_, i) => (
            <div key={i} className="archival-card h-[44px] bg-surface" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <div className="archival-card bg-surface px-6 py-10 text-center space-y-3">
          <p className="text-[14px] font-medium text-foreground">
            {(summary?.clusters_analyzed ?? 0) === 0
              ? 'No album or box-set clusters indexed yet'
              : 'All scanned clusters have clean disc and year alignment'}
          </p>
          <p className="text-[13px] text-muted-foreground max-w-[56ch] mx-auto">
            {(summary?.clusters_analyzed ?? 0) === 0
              ? 'Run a music folder scan to inspect legacy CD/Disk/Plate subfolders, flat multi-disc albums, duplicate track indices, and divergent years.'
              : 'Switch to All Clusters to inspect clean album roots and box sets.'}
          </p>
          <div className="pt-1 flex items-center justify-center gap-3">
            {(summary?.clusters_analyzed ?? 0) === 0 ? (
              <button
                type="button"
                onClick={onTriggerScan}
                className="border border-accent bg-accent px-4 py-2 text-[12px] font-medium text-accent-foreground hover:opacity-90 cursor-pointer"
              >
                Scan Music Root
              </button>
            ) : (
              <button
                type="button"
                onClick={() => setOnlyActionable(false)}
                className="border border-border bg-background px-3.5 py-1.5 text-[12px] font-medium text-foreground hover:border-border-strong cursor-pointer"
              >
                Show All Clusters
              </button>
            )}
          </div>
        </div>
      ) : (
        <div className="border border-border-side bg-background overflow-x-auto">
          <table className="w-full border-collapse text-left text-[13px]">
            <thead>
              <tr className="border-b border-border bg-surface text-[12px] text-muted-foreground">
                <th className="py-2.5 pl-4 pr-3 font-medium">Cluster &amp; Structure</th>
                <th className="py-2.5 px-3 font-medium">Unified Target</th>
                <th className="py-2.5 px-3 text-right font-medium">Discs / Tracks</th>
                <th className="py-2.5 pl-3 pr-4 text-right font-medium">Safety Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {items.map((plan) => {
                const isExpanded = expandedClusters.has(plan.cluster_rel_path);
                const hasCollision = plan.collisions.length > 0;
                const hasDuplicates = plan.duplicate_pairs.length > 0;

                return (
                  <tr
                    key={plan.cluster_rel_path}
                    className="align-top hover:bg-surface/60 transition-colors"
                  >
                    <td className="py-2.5 pl-4 pr-3 min-w-[260px]">
                      <div className="flex items-start gap-2">
                        <button
                          type="button"
                          onClick={() => toggleCluster(plan.cluster_rel_path)}
                          aria-expanded={isExpanded}
                          aria-label={`Toggle normalization details for ${plan.cluster_rel_path}`}
                          className="mt-0.5 text-muted-foreground hover:text-foreground cursor-pointer shrink-0"
                        >
                          {isExpanded ? (
                            <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                          ) : (
                            <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                          )}
                        </button>
                        <div className="min-w-0 space-y-0.5">
                          <div className="font-mono text-[12px] text-foreground break-all">
                            {plan.cluster_rel_path}
                          </div>
                          <div className="text-[12px] text-muted-foreground">
                            <span>{plan.role === 'BOX_SET_ROOT' ? 'Box Set' : 'Album Root'}</span>
                            {plan.is_flat_multi_disc && (
                              <>
                                <span aria-hidden="true"> · </span>
                                <span>Flat multi-disc</span>
                              </>
                            )}
                            {plan.subfolder_renames.length > 0 && (
                              <>
                                <span aria-hidden="true"> · </span>
                                <span className="font-mono tabular-nums">
                                  {plan.subfolder_renames.length} rename
                                  {plan.subfolder_renames.length === 1 ? '' : 's'}
                                </span>
                              </>
                            )}
                            {plan.distinct_years_found.length > 1 && (
                              <>
                                <span aria-hidden="true"> · </span>
                                <span className="text-warning">
                                  Years: {plan.distinct_years_found.join(', ')}
                                </span>
                              </>
                            )}
                          </div>

                          {isExpanded && (
                            <div className="mt-2 border-t border-border pt-2 space-y-2 text-[12px]">
                              {plan.collisions.length > 0 && (
                                <ul className="space-y-0.5 text-danger">
                                  {plan.collisions.map((c, idx) => (
                                    <li key={idx}>• {c}</li>
                                  ))}
                                </ul>
                              )}
                              {plan.duplicate_pairs.length > 0 && (
                                <div className="space-y-1 text-warning">
                                  {plan.duplicate_pairs.map((dup) => (
                                    <div key={`${dup.disc_no}-${dup.track_no}`}>
                                      Duplicate Disc {dup.disc_no} / Track {dup.track_no}:{' '}
                                      <span className="font-mono text-[11px]">
                                        {dup.track_paths.length} files
                                      </span>
                                    </div>
                                  ))}
                                </div>
                              )}
                              {plan.subfolder_renames.length > 0 && (
                                <div className="space-y-1">
                                  <div className="text-muted-foreground">Canonical Disc Renames</div>
                                  {plan.subfolder_renames.map((r) => (
                                    <div
                                      key={r.current_rel_path}
                                      className="flex flex-wrap items-baseline gap-2 font-mono text-[11px]"
                                    >
                                      <span className="text-muted-foreground">{r.current_name}</span>
                                      <span aria-hidden="true">→</span>
                                      <span
                                        className={
                                          r.status === 'COLLISION'
                                            ? 'text-danger font-medium'
                                            : 'text-success font-medium'
                                        }
                                      >
                                        {r.canonical_name}
                                      </span>
                                      <span className="text-muted-foreground">({r.status})</span>
                                    </div>
                                  ))}
                                </div>
                              )}
                              {plan.track_ops.length > 0 && (
                                <div className="space-y-1">
                                  <div className="text-muted-foreground">
                                    Track Plan ({plan.track_ops.length} tracks)
                                  </div>
                                  <ul className="space-y-0.5 font-mono text-[11px] text-muted-foreground max-h-[140px] overflow-y-auto">
                                    {plan.track_ops.slice(0, 10).map((op) => (
                                      <li key={op.current_path} className="truncate">
                                        D{op.proposed_disc_no ?? '?'}/{op.proposed_disc_total ?? '?'} · T
                                        {op.proposed_track_no ?? '?'} · {op.filename}
                                        {op.move_required ? ` → ${op.proposed_path}` : ''}
                                      </li>
                                    ))}
                                    {plan.track_ops.length > 10 && (
                                      <li>…and {plan.track_ops.length - 10} more</li>
                                    )}
                                  </ul>
                                </div>
                              )}
                            </div>
                          )}
                        </div>
                      </div>
                    </td>

                    <td className="py-2.5 px-3 min-w-[180px]">
                      <div className="space-y-0.5">
                        <div className="text-foreground font-medium">
                          {plan.unified_album || '—'}
                        </div>
                        <div className="text-[12px] text-muted-foreground">
                          <span>{plan.unified_album_artist || '—'}</span>
                          {plan.unified_year && (
                            <>
                              <span aria-hidden="true"> · </span>
                              <span className="font-mono tabular-nums">{plan.unified_year}</span>
                            </>
                          )}
                        </div>
                      </div>
                    </td>

                    <td className="py-2.5 px-3 text-right font-mono text-[12px] tabular-nums text-foreground whitespace-nowrap">
                      {plan.disc_total} disc{plan.disc_total === 1 ? '' : 's'} ·{' '}
                      {plan.track_ops.length} tracks
                    </td>

                    <td className="py-2.5 pl-3 pr-4 text-right whitespace-nowrap text-[12px] font-medium">
                      {hasCollision ? (
                        <span className="text-danger">Collision Guard</span>
                      ) : hasDuplicates ? (
                        <span className="text-warning">Duplicate Pairs</span>
                      ) : plan.needs_action ? (
                        <span className="text-foreground">Ready</span>
                      ) : (
                        <span className="text-success">Clean</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
