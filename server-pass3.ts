import type {Express, Request, Response} from 'express';
import fs from 'node:fs';
import path from 'node:path';
import type {Pass2StoreHandle, ProposalRecord} from './server-pass2';

export interface PreviewMountStatus {
  label: string;
  path: string;
  exists: boolean;
  readable: boolean;
  writable: boolean;
  read_only_enforced: boolean;
}

interface RollbackItemRecord {
  id: number;
  batch_id: number;
  proposal_id: number | null;
  proposal_item_id: number | null;
  library_root: string;
  is_control4_mirror: boolean;
  original_path: string;
  new_path: string;
  original_tags: Record<string, unknown>;
  applied_tags: Record<string, unknown>;
  artwork_backup_path: string | null;
  artwork_original_mime: string | null;
  artwork_original_bytes: number;
  artwork_new_bytes: number;
  sidecar_moves: Array<{from: string; to: string}>;
  status: 'completed' | 'failed' | 'rolled_back' | 'rollback_failed';
  error_message: string | null;
  executed_at: string;
  rolled_back_at: string | null;
}

interface ExecutionBatchRecord {
  id: number;
  status: 'running' | 'completed' | 'completed_with_errors' | 'failed' | 'rolled_back';
  started_at: string;
  completed_at: string | null;
  rolled_back_at: string | null;
  optimize_artwork: boolean;
  mirror_control4: boolean;
  relocate_files: boolean;
  total_items: number;
  succeeded_items: number;
  failed_items: number;
  artwork_optimized_count: number;
  artwork_bytes_saved: number;
  mirrored_items_count: number;
  proposal_ids: number[];
  error_message: string | null;
  items: RollbackItemRecord[];
}

function validateJellyfinUrl(raw: string): URL {
  const parsed = new URL(raw.trim().replace(/\/+$/, ''));
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    throw new Error('JELLYFIN_URL must use http:// or https://');
  }
  return parsed;
}

export function registerPass3Routes(
  app: Express,
  pass2Store: Pass2StoreHandle,
  getMounts: () => PreviewMountStatus[],
): void {
  let nextBatchId = 1;
  let nextRollbackItemId = 1;
  const batches = new Map<number, ExecutionBatchRecord>();

  function getReadyProposals(proposalIds?: number[]): ProposalRecord[] {
    const idSet = Array.isArray(proposalIds) && proposalIds.length > 0 ? new Set(proposalIds) : null;
    return pass2Store
      .getProposals()
      .filter(
        (p) =>
          (p.status === 'approved' || p.status === 'edited') &&
          (!idSet || idSet.has(p.id)),
      )
      .sort((a, b) => a.id - b.id);
  }

  // GET /api/batches/preflight
  app.get('/api/batches/preflight', (_req: Request, res: Response) => {
    const mounts = getMounts();
    const jfMount = mounts.find((m) => m.label === 'jellyfin');
    const c4Mount = mounts.find((m) => m.label === 'control4');
    const ready = getReadyProposals();

    const seenPaths = new Set<string>();
    let totalTracks = 0;
    let tagWrites = 0;
    let fileMoves = 0;

    const proposals = ready.map((p) => {
      let pTracks = 0;
      let pMoves = 0;
      for (const item of p.items) {
        if (seenPaths.has(item.current_path)) continue;
        seenPaths.add(item.current_path);
        pTracks += 1;
        totalTracks += 1;
        if (item.changed_fields.some((f) => f !== 'path')) tagWrites += 1;
        if (item.current_path !== item.proposed_path) {
          fileMoves += 1;
          pMoves += 1;
        }
      }
      return {
        id: p.id,
        kind: p.kind,
        status: p.status,
        summary: p.summary,
        track_count: pTracks,
        move_count: pMoves,
        target_album_artist: p.target_album_artist,
        target_album: p.target_album,
        target_year: p.target_year,
      };
    });

    res.json({
      ready_proposals_count: proposals.length,
      total_tracks: totalTracks,
      tag_writes_count: tagWrites,
      file_moves_count: fileMoves,
      oversized_artwork_count: 0,
      control4_mirror_candidates: 0,
      control4_mount_writable: Boolean(c4Mount?.writable),
      jellyfin_mount_writable: Boolean(jfMount?.writable),
      any_mount_writable: mounts.some((m) => m.writable),
      proposals,
    });
  });

  // POST /api/batches/execute
  app.post('/api/batches/execute', (req: Request, res: Response) => {
    const body = (req.body || {}) as {
      proposal_ids?: number[];
      optimize_artwork?: boolean;
      mirror_control4?: boolean;
      relocate_files?: boolean;
    };
    const ready = getReadyProposals(body.proposal_ids);
    if (ready.length === 0) {
      res.status(400).json({detail: 'No approved or edited proposals are queued for execution'});
      return;
    }

    const mounts = getMounts();
    const mountMap = new Map(mounts.map((m) => [m.label, m]));
    const allowedRoots = mounts
      .filter((m) => m.exists && m.writable)
      .map((m) => path.resolve(m.path));

    for (const p of ready) {
      for (const item of p.items) {
        const m = mountMap.get(item.library_root);
        if (!m || !m.writable) {
          res.status(403).json({
            detail: `Mount '${item.library_root}' is read-only. Run scripts/enable-rw-pass3.ps1 after verifying the E2E rollback test.`,
          });
          return;
        }
      }
    }

    const batchId = nextBatchId++;
    const startedAt = new Date().toISOString();
    const items: RollbackItemRecord[] = [];
    const seenPaths = new Set<string>();
    const relocateFiles = body.relocate_files !== false;
    let succeeded = 0;
    let failed = 0;

    for (const p of ready) {
      for (const item of p.items) {
        if (seenPaths.has(item.current_path)) continue;
        seenPaths.add(item.current_path);
        const execAt = new Date().toISOString();
        const origResolved = path.resolve(item.current_path);
        const targetResolved = relocateFiles ? path.resolve(item.proposed_path) : origResolved;
        const inAllowed = (candidate: string) =>
          allowedRoots.some(
            (root) => candidate === root || candidate.startsWith(root + path.sep),
          );

        const originalTags = {
          artist: item.current_artist,
          album_artist: item.current_album_artist,
          album: item.current_album,
          title: item.current_title,
          track_no: item.current_track_no,
          disc_no: item.current_disc_no,
          year: item.current_year,
        };
        const appliedTags = {
          artist: item.proposed_artist,
          album_artist: item.proposed_album_artist,
          album: item.proposed_album,
          title: item.proposed_title,
          track_no: item.proposed_track_no,
          disc_no: item.proposed_disc_no,
          year: item.proposed_year,
        };

        try {
          if (!inAllowed(origResolved) || !inAllowed(targetResolved)) {
            throw new Error('Path escapes configured writable music roots');
          }
          if (!fs.existsSync(origResolved)) {
            throw new Error(`Audio file not found on disk: ${origResolved}`);
          }
          if (relocateFiles && origResolved !== targetResolved) {
            fs.mkdirSync(path.dirname(targetResolved), {recursive: true});
            fs.renameSync(origResolved, targetResolved);
          }
          items.push({
            id: nextRollbackItemId++,
            batch_id: batchId,
            proposal_id: p.id,
            proposal_item_id: item.id,
            library_root: item.library_root,
            is_control4_mirror: false,
            original_path: origResolved.replace(/\\/g, '/'),
            new_path: targetResolved.replace(/\\/g, '/'),
            original_tags: originalTags,
            applied_tags: appliedTags,
            artwork_backup_path: null,
            artwork_original_mime: null,
            artwork_original_bytes: 0,
            artwork_new_bytes: 0,
            sidecar_moves: [],
            status: 'completed',
            error_message: null,
            executed_at: execAt,
            rolled_back_at: null,
          });
          succeeded += 1;
        } catch (err) {
          failed += 1;
          items.push({
            id: nextRollbackItemId++,
            batch_id: batchId,
            proposal_id: p.id,
            proposal_item_id: item.id,
            library_root: item.library_root,
            is_control4_mirror: false,
            original_path: item.current_path,
            new_path: item.current_path,
            original_tags: originalTags,
            applied_tags: appliedTags,
            artwork_backup_path: null,
            artwork_original_mime: null,
            artwork_original_bytes: 0,
            artwork_new_bytes: 0,
            sidecar_moves: [],
            status: 'failed',
            error_message: err instanceof Error ? err.message : 'Execution failed',
            executed_at: execAt,
            rolled_back_at: null,
          });
        }
      }
    }

    const proposalIds = ready.map((p) => p.id);
    if (succeeded > 0) {
      pass2Store.setProposalStatus(proposalIds, 'applied');
    }

    const batch: ExecutionBatchRecord = {
      id: batchId,
      status: failed === 0 && succeeded > 0 ? 'completed' : succeeded > 0 ? 'completed_with_errors' : 'failed',
      started_at: startedAt,
      completed_at: new Date().toISOString(),
      rolled_back_at: null,
      optimize_artwork: body.optimize_artwork !== false,
      mirror_control4: Boolean(body.mirror_control4),
      relocate_files: relocateFiles,
      total_items: items.length,
      succeeded_items: succeeded,
      failed_items: failed,
      artwork_optimized_count: 0,
      artwork_bytes_saved: 0,
      mirrored_items_count: 0,
      proposal_ids: proposalIds,
      error_message: failed > 0 ? `${failed} file(s) failed during execution` : null,
      items,
    };
    batches.set(batchId, batch);
    res.status(201).json(batch);
  });

  // GET /api/batches
  app.get('/api/batches', (_req: Request, res: Response) => {
    const list = Array.from(batches.values())
      .sort((a, b) => b.id - a.id)
      .map((b) => ({...b, items: []}));
    res.json({items: list, total: list.length});
  });

  // GET /api/batches/:id
  app.get('/api/batches/:id', (req: Request, res: Response) => {
    const id = Number(req.params.id);
    const batch = batches.get(id);
    if (!batch) {
      res.status(404).json({detail: 'Execution batch not found'});
      return;
    }
    res.json(batch);
  });

  // POST /api/batches/:id/rollback
  app.post('/api/batches/:id/rollback', (req: Request, res: Response) => {
    const id = Number(req.params.id);
    const batch = batches.get(id);
    if (!batch) {
      res.status(404).json({detail: 'Execution batch not found'});
      return;
    }
    if (batch.status === 'rolled_back') {
      res.status(400).json({detail: `Batch #${id} has already been rolled back`});
      return;
    }

    const mounts = getMounts();
    const allowedRoots = mounts
      .filter((m) => m.exists && m.writable)
      .map((m) => path.resolve(m.path));
    const inAllowed = (candidate: string) =>
      allowedRoots.some(
        (root) => candidate === root || candidate.startsWith(root + path.sep),
      );

    const now = new Date().toISOString();
    let restored = 0;
    let failedRestores = 0;

    for (const item of [...batch.items].reverse()) {
      if (item.status !== 'completed') continue;
      try {
        const curResolved = path.resolve(item.new_path);
        const origResolved = path.resolve(item.original_path);
        if (!inAllowed(curResolved) || !inAllowed(origResolved)) {
          throw new Error('Rollback path escapes configured writable music roots');
        }
        if (curResolved !== origResolved && fs.existsSync(curResolved)) {
          fs.mkdirSync(path.dirname(origResolved), {recursive: true});
          fs.renameSync(curResolved, origResolved);
        }
        item.status = 'rolled_back';
        item.rolled_back_at = now;
        item.error_message = null;
        restored += 1;
      } catch (err) {
        item.status = 'rollback_failed';
        item.error_message = err instanceof Error ? err.message : 'Rollback failed';
        failedRestores += 1;
      }
    }

    let reopened = 0;
    if (failedRestores === 0) {
      batch.status = 'rolled_back';
      batch.rolled_back_at = now;
      reopened = pass2Store.setProposalStatus(batch.proposal_ids, 'approved');
    } else {
      batch.status = 'completed_with_errors';
      batch.error_message = `${failedRestores} item(s) failed to restore`;
    }

    res.json({
      batch,
      restored_items: restored,
      failed_restorations: failedRestores,
      restored_artwork_count: 0,
      restored_sidecars_count: 0,
      reopened_proposals_count: reopened,
    });
  });

  // GET /api/sync/status
  app.get('/api/sync/status', (_req: Request, res: Response) => {
    const rawUrl = (process.env.JELLYFIN_URL || '').trim();
    const apiKey = (process.env.JELLYFIN_API_KEY || '').trim();
    let configured = false;
    let host: string | null = null;
    if (rawUrl && apiKey) {
      try {
        const parsed = validateJellyfinUrl(rawUrl);
        host = parsed.host;
        configured = true;
      } catch {
        configured = false;
      }
    }
    const mounts = getMounts();
    const c4 = mounts.find((m) => m.label === 'control4');
    const latest = Array.from(batches.values()).sort((a, b) => b.id - a.id)[0];

    res.json({
      jellyfin_configured: configured,
      jellyfin_url_host: host,
      control4_mount_present: Boolean(c4?.exists),
      control4_mount_writable: Boolean(c4?.writable),
      last_batch_id: latest?.id ?? null,
      last_batch_at: latest ? latest.completed_at || latest.started_at : null,
    });
  });

  // POST /api/sync/jellyfin
  app.post('/api/sync/jellyfin', async (_req: Request, res: Response) => {
    const rawUrl = (process.env.JELLYFIN_URL || '').trim();
    const apiKey = (process.env.JELLYFIN_API_KEY || '').trim();
    if (!rawUrl || !apiKey) {
      res.status(400).json({
        detail:
          'Jellyfin sync is not configured. Set JELLYFIN_URL and JELLYFIN_API_KEY in D:\\Jellyserve\\.env.',
      });
      return;
    }

    let baseUrl: string;
    try {
      const parsed = validateJellyfinUrl(rawUrl);
      baseUrl = parsed.toString().replace(/\/+$/, '');
    } catch (err) {
      res.status(400).json({detail: err instanceof Error ? err.message : 'Invalid JELLYFIN_URL'});
      return;
    }

    const headers = {'X-Emby-Token': apiKey, Accept: 'application/json'};
    const triggeredAt = new Date().toISOString();

    try {
      let musicId: string | null = null;
      let musicName = 'Music';
      try {
        const vfRes = await fetch(`${baseUrl}/Library/VirtualFolders`, {headers});
        if (vfRes.ok) {
          const folders = (await vfRes.json()) as Array<Record<string, unknown>>;
          if (Array.isArray(folders)) {
            for (const f of folders) {
              const colType = String(f.CollectionType || '').toLowerCase();
              const name = String(f.Name || '');
              if (f.ItemId && (colType === 'music' || name.toLowerCase().includes('music'))) {
                musicId = String(f.ItemId);
                musicName = name || 'Music';
                break;
              }
            }
          }
        }
      } catch {
        musicId = null;
      }

      if (musicId) {
        const refreshRes = await fetch(
          `${baseUrl}/Items/${encodeURIComponent(musicId)}/Refresh?Recursive=true&ImageRefreshMode=Default&MetadataRefreshMode=Default&ReplaceAllImages=false&ReplaceAllMetadata=false`,
          {method: 'POST', headers},
        );
        if (refreshRes.status === 200 || refreshRes.status === 204) {
          res.json({
            ok: true,
            status_code: refreshRes.status,
            target: 'music_library',
            library_id: musicId,
            message: `Triggered Jellyfin '${musicName}' library refresh (HTTP ${refreshRes.status}).`,
            triggered_at: triggeredAt,
          });
          return;
        }
      }

      const fullRes = await fetch(`${baseUrl}/Library/Refresh`, {method: 'POST', headers});
      if (fullRes.status === 200 || fullRes.status === 204) {
        res.json({
          ok: true,
          status_code: fullRes.status,
          target: 'full_library',
          library_id: null,
          message: `Triggered full Jellyfin library refresh (HTTP ${fullRes.status}).`,
          triggered_at: triggeredAt,
        });
        return;
      }

      res.status(502).json({detail: `Jellyfin refresh returned HTTP ${fullRes.status}`});
    } catch (err) {
      res.status(502).json({
        detail: err instanceof Error ? `Unable to reach Jellyfin server: ${err.message}` : 'Unable to reach Jellyfin server',
      });
    }
  });
}
