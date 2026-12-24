import type {ProposalItemRecord} from '../lib/api';
import {formatTrackIndex} from '../lib/utils';

interface TagDiffTableProps {
  items: ProposalItemRecord[];
}

interface FieldDiffRow {
  label: string;
  before: string;
  after: string;
}

function formatFieldVal(val: string | number | null | undefined): string {
  if (val === null || val === undefined || String(val).trim() === '') {
    return '(blank)';
  }
  return String(val);
}

function collectTagDiffs(item: ProposalItemRecord): FieldDiffRow[] {
  const rows: FieldDiffRow[] = [];
  if (item.current_album_artist !== item.proposed_album_artist) {
    rows.push({
      label: 'Album Artist',
      before: formatFieldVal(item.current_album_artist),
      after: formatFieldVal(item.proposed_album_artist),
    });
  }
  if (item.current_artist !== item.proposed_artist) {
    rows.push({
      label: 'Artist',
      before: formatFieldVal(item.current_artist),
      after: formatFieldVal(item.proposed_artist),
    });
  }
  if (item.current_album !== item.proposed_album) {
    rows.push({
      label: 'Album',
      before: formatFieldVal(item.current_album),
      after: formatFieldVal(item.proposed_album),
    });
  }
  if (item.current_year !== item.proposed_year) {
    rows.push({
      label: 'Year',
      before: formatFieldVal(item.current_year),
      after: formatFieldVal(item.proposed_year),
    });
  }
  if (
    item.current_disc_no !== item.proposed_disc_no ||
    item.current_track_no !== item.proposed_track_no
  ) {
    rows.push({
      label: 'Disc / Track',
      before: formatTrackIndex(item.current_disc_no, item.current_track_no),
      after: formatTrackIndex(item.proposed_disc_no, item.proposed_track_no),
    });
  }
  return rows;
}

export function TagDiffTable({items}: TagDiffTableProps) {
  if (items.length === 0) {
    return (
      <div className="py-4 text-[13px] text-muted-foreground">
        No per-track tag changes queued for this proposal.
      </div>
    );
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-left text-[12px]">
        <thead>
          <tr className="border-b border-border text-muted-foreground">
            <th className="py-2 pr-3 font-medium whitespace-nowrap">#</th>
            <th className="py-2 pr-4 font-medium whitespace-nowrap">Track</th>
            <th className="py-2 pr-4 font-medium whitespace-nowrap">
              Tag Changes (Before / After)
            </th>
            <th className="py-2 font-medium whitespace-nowrap">
              Proposed Target Path
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border/80">
          {items.map((item) => {
            const diffs = collectTagDiffs(item);
            const pathChanged = item.current_path !== item.proposed_path;
            const artistPreservedWithGuest =
              Boolean(item.current_artist) &&
              item.current_artist === item.proposed_artist &&
              item.proposed_album_artist &&
              item.current_artist !== item.proposed_album_artist;

            return (
              <tr
                key={item.id}
                className="align-top transition-colors hover:bg-surface/70"
              >
                <td className="py-3 pr-3 font-mono tabular-nums text-muted-foreground whitespace-nowrap">
                  {formatTrackIndex(
                    item.proposed_disc_no ?? item.current_disc_no,
                    item.proposed_track_no ?? item.current_track_no,
                  )}
                </td>

                <td className="py-3 pr-4 min-w-[160px] space-y-1">
                  <div className="font-medium text-foreground">
                    {item.current_title || '(Untitled Track)'}
                  </div>
                  <div className="text-[11px] text-muted-foreground">
                    <span>Track Artist: </span>
                    <span className="text-foreground-secondary">
                      {item.proposed_artist || '(blank)'}
                    </span>
                    {artistPreservedWithGuest && (
                      <span className="text-muted-foreground">
                        {' '}
                        · preserved
                      </span>
                    )}
                  </div>
                </td>

                <td className="py-3 pr-4 min-w-[260px]">
                  {diffs.length === 0 ? (
                    <span className="text-muted-foreground">
                      Path consolidation only
                    </span>
                  ) : (
                    <div className="space-y-2">
                      {diffs.map((d) => (
                        <div key={d.label} className="space-y-0.5">
                          <div className="text-[11px] font-medium text-muted-foreground">
                            {d.label}
                          </div>
                          <div className="flex flex-col gap-0.5 font-mono text-[11px] tabular-nums">
                            <div className="inline-flex items-baseline gap-1.5 bg-danger-surface px-1.5 py-0.5 text-danger border border-danger-border">
                              <span
                                aria-label="Before"
                                className="select-none font-semibold"
                              >
                                −
                              </span>
                              <span className="text-[10px] text-muted-foreground">
                                Before:
                              </span>
                              <span className="line-through break-all">
                                {d.before}
                              </span>
                            </div>
                            <div className="inline-flex items-baseline gap-1.5 bg-success-surface px-1.5 py-0.5 text-success border border-success-border">
                              <span
                                aria-label="After"
                                className="select-none font-semibold"
                              >
                                +
                              </span>
                              <span className="text-[10px] text-muted-foreground">
                                After:
                              </span>
                              <span className="font-medium break-all">
                                {d.after}
                              </span>
                            </div>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </td>

                <td className="py-3 min-w-[260px] font-mono text-[11px] tabular-nums space-y-1">
                  {pathChanged ? (
                    <>
                      <div className="flex items-baseline gap-1.5 text-danger break-all">
                        <span aria-hidden="true" className="select-none shrink-0">
                          −
                        </span>
                        <span className="line-through opacity-90">
                          {item.current_path}
                        </span>
                      </div>
                      <div className="flex items-baseline gap-1.5 text-success break-all font-medium">
                        <span aria-hidden="true" className="select-none shrink-0">
                          +
                        </span>
                        <span>{item.proposed_path}</span>
                      </div>
                    </>
                  ) : (
                    <div className="text-muted-foreground break-all">
                      {item.proposed_path}
                    </div>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
