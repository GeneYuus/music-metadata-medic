import crypto from 'node:crypto';
import type {Express, Request, Response} from 'express';
import fs from 'node:fs';
import path from 'node:path';
import type {MmPass1State} from './server-mm-pass1';
import type {Pass2StoreHandle} from './server-pass2';
import type {PreviewMountStatus} from './server-pass3';

type JellyfinScope = 'music' | 'movies' | 'tv';

interface MusicRollbackItemRecord {
  id: number;
  batch_id: number;
  track_id: number | null;
  finding_id: number | null;
  proposal_id: number | null;
  original_path: string;
  new_path: string;
  original_tags: Record<string, unknown>;
  applied_tags: Record<string, unknown>;
  stripped_mb_ids: Record<string, string[]>;
  writer_status: string;
  file_moved: boolean;
  status: 'in_progress' | 'completed' | 'skipped' | 'error' | 'rolled_back' | 'rollback_failed';
  error_message: string | null;
  executed_at: string;
  rolled_back_at: string | null;
}

interface MusicRollbackBatchRecord {
  batch_id: number;
  job_id: string;
  created_at: string;
  started_at: string;
  completed_at: string | null;
  rolled_back_at: string | null;
  description: string;
  status: 'in_progress' | 'completed' | 'completed_with_errors' | 'failed' | 'rolled_back';
  relocate_files: boolean;
  total_items: number;
  processed_items: number;
  succeeded_items: number;
  skipped_items: number;
  failed_items: number;
  progress_pct: number;
  trigger_jellyfin_refresh: boolean;
  jellyfin_refresh_status: string | null;
  finding_ids: number[];
  proposal_ids: number[];
  error_message: string | null;
  items: MusicRollbackItemRecord[];
}

const DEFAULT_JELLYFIN_MUSIC_LIB_ID = '7e64e319657a9516ec78490da03edccb';
const CONTROL4_SMB_PATH = '\\\\192.168.10.178\\Music';

const EXPECTED_MAGIC_BY_EXT: Record<string, Set<string>> = {
  '.flac': new Set(['flac']),
  '.mp3': new Set(['mp3']),
  '.m4a': new Set(['m4a']),
  '.mp4': new Set(['m4a']),
  '.aac': new Set(['aac', 'mp3', 'm4a']),
  '.ogg': new Set(['ogg']),
  '.wma': new Set(['wma']),
  '.dsf': new Set(['dsf']),
  '.wav': new Set(['riff']),
};

function validateJellyfinUrl(raw: string): URL {
  const parsed = new URL(raw.trim().replace(/\/+$/, ''));
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    throw new Error('JELLYFIN_URL must use http:// or https://');
  }
  return parsed;
}

function buildJellyfinHeaders(apiKey: string): Record<string, string> {
  return {
    Authorization: `MediaBrowser Token="${apiKey}"`,
    'X-Emby-Token': apiKey,
    Accept: 'application/json',
  };
}

function isAppleDoubleName(filePath: string): boolean {
  const base = path.basename(filePath);
  return base.startsWith('._') || base === '.DS_Store' || base === 'Thumbs.db';
}

function detectMagicContainer(filePath: string): string | null {
  try {
    const fd = fs.openSync(filePath, 'r');
    try {
      const buf = Buffer.alloc(32);
      const n = fs.readSync(fd, buf, 0, 32, 0);
      if (n < 4) return null;
      if (buf.subarray(0, 4).equals(Buffer.from('fLaC'))) return 'flac';
      if (buf.subarray(0, 3).equals(Buffer.from('ID3'))) return 'mp3';
      if (n >= 8 && buf.subarray(4, 8).equals(Buffer.from('ftyp'))) return 'm4a';
      if (buf.subarray(0, 4).equals(Buffer.from('OggS'))) return 'ogg';
      if (buf.subarray(0, 4).equals(Buffer.from('RIFF'))) return 'riff';
      if (buf.subarray(0, 4).equals(Buffer.from('DSD '))) return 'dsf';
      if (buf[0] === 0xff && (buf[1] & 0xe0) === 0xe0) {
        return ((buf[1] >> 1) & 0x03) === 0 ? 'aac' : 'mp3';
      }
      return null;
    } finally {
      fs.closeSync(fd);
    }
  } catch {
    return null;
  }
}

function isWithinAllowedRoots(candidate: string, allowedRoots: string[]): boolean {
  const resolved = path.resolve(candidate);
  return allowedRoots.some((root) => resolved === root || resolved.startsWith(root + path.sep));
}

async function pollJellyfinScanTask(): Promise<{
  configured: boolean;
  reachable: boolean;
  urlHost: string | null;
  state: string;
  progressPct: number | null;
  error: string | null;
}> {
  const rawUrl = (process.env.JELLYFIN_URL || '').trim();
  const apiKey = (process.env.JELLYFIN_API_KEY || '').trim();
  if (!rawUrl || !apiKey) {
    return {
      configured: false,
      reachable: false,
      urlHost: null,
      state: 'Unconfigured',
      progressPct: null,
      error: null,
    };
  }
  let baseUrl: string;
  let host: string;
  try {
    const parsed = validateJellyfinUrl(rawUrl);
    baseUrl = parsed.toString().replace(/\/+$/, '');
    host = parsed.host;
  } catch (err) {
    return {
      configured: false,
      reachable: false,
      urlHost: null,
      state: 'Invalid',
      progressPct: null,
      error: err instanceof Error ? err.message : 'Invalid JELLYFIN_URL',
    };
  }

  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 4000);
    try {
      const resp = await fetch(`${baseUrl}/ScheduledTasks`, {
        headers: buildJellyfinHeaders(apiKey),
        signal: controller.signal,
      });
      if (!resp.ok) {
        return {
          configured: true,
          reachable: false,
          urlHost: host,
          state: 'Unknown',
          progressPct: null,
          error: `ScheduledTasks returned HTTP ${resp.status}`,
        };
      }
      const tasks = (await resp.json()) as Array<Record<string, unknown>>;
      const scanTask = Array.isArray(tasks)
        ? tasks.find((t) => {
            const name = String(t.Name || '').toLowerCase();
            const key = String(t.Key || '').toLowerCase();
            return key === 'refreshlibrary' || name.includes('scan media library');
          })
        : undefined;
      if (!scanTask) {
        return {
          configured: true,
          reachable: true,
          urlHost: host,
          state: 'Idle',
          progressPct: 0,
          error: null,
        };
      }
      const state = String(scanTask.State || 'Idle');
      const rawPct = scanTask.CurrentProgressPercentage;
      const progressPct =
        typeof rawPct === 'number'
          ? Math.round(rawPct * 100) / 100
          : state.toLowerCase() === 'idle'
            ? 0
            : null;
      return {
        configured: true,
        reachable: true,
        urlHost: host,
        state,
        progressPct,
        error: null,
      };
    } finally {
      clearTimeout(timer);
    }
  } catch (err) {
    return {
      configured: true,
      reachable: false,
      urlHost: host,
      state: 'Unreachable',
      progressPct: null,
      error: err instanceof Error ? err.message : 'Unable to reach Jellyfin',
    };
  }
}

async function triggerJellyfinRefreshScope(scope: JellyfinScope): Promise<{
  ok: boolean;
  status_code: number;
  target: string;
  scope: JellyfinScope;
  library_id: string | null;
  message: string;
  triggered_at: string;
}> {
  const rawUrl = (process.env.JELLYFIN_URL || '').trim();
  const apiKey = (process.env.JELLYFIN_API_KEY || '').trim();
  if (!rawUrl || !apiKey) {
    throw Object.assign(
      new Error('Jellyfin sync is not configured. Set JELLYFIN_URL and JELLYFIN_API_KEY in D:\\Jellyserve\\.env.'),
      {statusCode: 400},
    );
  }
  const parsed = validateJellyfinUrl(rawUrl);
  const baseUrl = parsed.toString().replace(/\/+$/, '');
  const headers = buildJellyfinHeaders(apiKey);
  const triggeredAt = new Date().toISOString();

  const envLibId =
    scope === 'music'
      ? (process.env.JELLYFIN_MUSIC_LIB_ID || DEFAULT_JELLYFIN_MUSIC_LIB_ID).trim()
      : scope === 'movies'
        ? (process.env.JELLYFIN_MOVIES_LIB_ID || '').trim()
        : (process.env.JELLYFIN_TV_LIB_ID || '').trim();

  let targetLibId: string | null = envLibId || null;
  let targetLibName = scope.charAt(0).toUpperCase() + scope.slice(1);

  if (!targetLibId) {
    try {
      const vfRes = await fetch(`${baseUrl}/Library/VirtualFolders`, {headers});
      if (vfRes.ok) {
        const folders = (await vfRes.json()) as Array<Record<string, unknown>>;
        if (Array.isArray(folders)) {
          for (const f of folders) {
            const colType = String(f.CollectionType || '').toLowerCase();
            const name = String(f.Name || '');
            if (!f.ItemId) continue;
            const matched =
              (scope === 'music' && (colType === 'music' || name.toLowerCase().includes('music'))) ||
              (scope === 'movies' && (colType === 'movies' || name.toLowerCase().includes('movie'))) ||
              (scope === 'tv' && (colType === 'tvshows' || colType === 'tv' || name.toLowerCase().includes('tv')));
            if (matched) {
              targetLibId = String(f.ItemId);
              targetLibName = name || targetLibName;
              break;
            }
          }
        }
      }
    } catch {
      targetLibId = scope === 'music' ? DEFAULT_JELLYFIN_MUSIC_LIB_ID : null;
    }
  }

  if (targetLibId) {
    const refreshUrl =
      `${baseUrl}/Items/${encodeURIComponent(targetLibId)}/Refresh` +
      `?Recursive=true&MetadataRefreshMode=FullRefresh&ImageRefreshMode=Default` +
      `&ReplaceAllMetadata=true&ReplaceAllImages=false`;
    const refreshRes = await fetch(refreshUrl, {method: 'POST', headers});
    if (refreshRes.status === 200 || refreshRes.status === 204) {
      return {
        ok: true,
        status_code: refreshRes.status,
        target: `${scope}_library`,
        scope,
        library_id: targetLibId,
        message: `Triggered Jellyfin '${targetLibName}' FullRefresh (HTTP ${refreshRes.status}).`,
        triggered_at: triggeredAt,
      };
    }
  }

  const fullRes = await fetch(`${baseUrl}/Library/Refresh`, {method: 'POST', headers});
  if (fullRes.status === 200 || fullRes.status === 204) {
    return {
      ok: true,
      status_code: fullRes.status,
      target: 'full_library',
      scope,
      library_id: null,
      message: `Triggered full Jellyfin library refresh (HTTP ${fullRes.status}).`,
      triggered_at: triggeredAt,
    };
  }

  throw Object.assign(new Error(`Jellyfin refresh returned HTTP ${fullRes.status}`), {statusCode: 502});
}

export function registerMmPass3Routes(
  app: Express,
  mmPass1State: MmPass1State,
  pass2Store: Pass2StoreHandle,
  getMounts: () => PreviewMountStatus[],
): void {
  let nextBatchId = 1;
  let nextItemId = 1;
  const batches = new Map<number, MusicRollbackBatchRecord>();
  const batchByJobId = new Map<string, MusicRollbackBatchRecord>();

  let control4DirtyCount = 0;
  let control4LastDirtyAt: string | null = null;
  let control4LastAckAt: string | null = null;
  let jellyfinLastRefreshAt: string | null = null;

  function getAllowedRoots(): string[] {
    const roots = new Set<string>();
    const musicRoot = (process.env.MUSIC_ROOT || '/media/music').trim();
    if (musicRoot) roots.add(path.resolve(musicRoot));
    for (const m of getMounts()) {
      if (m.path) roots.add(path.resolve(m.path));
    }
    return Array.from(roots);
  }

  // POST /api/music/apply
  app.post('/api/music/apply', async (req: Request, res: Response) => {
    const body = (req.body || {}) as {
      items?: Array<{
        path?: string;
        track_id?: number;
        finding_id?: number;
        proposal_id?: number;
        target_path?: string;
        tags?: Record<string, unknown>;
        artist?: string;
        album_artist?: string;
        album?: string;
        title?: string;
        track_no?: number;
        disc_no?: number;
        year?: number;
      }>;
      finding_ids?: number[];
      proposal_ids?: number[];
      description?: string;
      relocate_files?: boolean;
      strip_mb_ids?: boolean;
      trigger_jellyfin_refresh?: boolean;
      wait?: boolean;
    };

    const relocateFiles = Boolean(body.relocate_files);
    const triggerJf = body.trigger_jellyfin_refresh !== false;
    const allowedRoots = getAllowedRoots();

    interface WorkEntry {
      path: string;
      track_id: number | null;
      finding_id: number | null;
      proposal_id: number | null;
      target_path: string | null;
      tags: Record<string, unknown>;
    }

    const workEntries: WorkEntry[] = [];
    const appliedProposalIds: number[] = [];

    if (Array.isArray(body.items) && body.items.length > 0) {
      for (const raw of body.items) {
        const trackMatch = raw.track_id
          ? mmPass1State.getTracks().find((t) => t.id === raw.track_id)
          : undefined;
        const resolvedPath = raw.path || trackMatch?.path;
        if (!resolvedPath) {
          res.status(400).json({detail: "Each apply item must provide either 'path' or a valid 'track_id'"});
          return;
        }
        const tags: Record<string, unknown> = {...(raw.tags || {})};
        for (const k of ['artist', 'album_artist', 'album', 'title', 'track_no', 'disc_no', 'year'] as const) {
          if (raw[k] !== undefined && tags[k] === undefined) {
            tags[k] = raw[k];
          }
        }
        workEntries.push({
          path: resolvedPath,
          track_id: raw.track_id ?? trackMatch?.id ?? null,
          finding_id: raw.finding_id ?? null,
          proposal_id: raw.proposal_id ?? null,
          target_path: raw.target_path ?? null,
          tags,
        });
      }
    } else if (Array.isArray(body.proposal_ids) || !body.finding_ids?.length) {
      const idSet = Array.isArray(body.proposal_ids) && body.proposal_ids.length > 0
        ? new Set(body.proposal_ids)
        : null;
      const ready = pass2Store
        .getProposals()
        .filter((p) => (p.status === 'approved' || p.status === 'edited') && (!idSet || idSet.has(p.id)));
      for (const p of ready) {
        appliedProposalIds.push(p.id);
        for (const item of p.items) {
          workEntries.push({
            path: item.current_path,
            track_id: item.track_id,
            finding_id: null,
            proposal_id: p.id,
            target_path: item.proposed_path,
            tags: {
              artist: item.proposed_artist,
              album_artist: item.proposed_album_artist,
              album: item.proposed_album,
              title: item.proposed_title,
              track_no: item.proposed_track_no,
              disc_no: item.proposed_disc_no,
              year: item.proposed_year,
            },
          });
        }
      }
    }

    if (workEntries.length === 0) {
      res.status(400).json({detail: 'No eligible tracks, audit findings, or approved proposals found to apply'});
      return;
    }

    for (const w of workEntries) {
      if (!isWithinAllowedRoots(w.path, allowedRoots)) {
        res.status(403).json({detail: `Path '${w.path}' is outside configured music library roots`});
        return;
      }
      if (relocateFiles && w.target_path && !isWithinAllowedRoots(w.target_path, allowedRoots)) {
        res.status(403).json({detail: `Target path '${w.target_path}' is outside configured music library roots`});
        return;
      }
    }

    const now = new Date().toISOString();
    const batchId = nextBatchId++;
    const jobId = `mm-music-${crypto.randomBytes(6).toString('hex')}`;
    const rbItems: MusicRollbackItemRecord[] = [];
    let succeeded = 0;
    let skipped = 0;
    let failed = 0;

    for (const w of workEntries) {
      const execAt = new Date().toISOString();
      const origPath = path.resolve(w.path);
      const trackRef = mmPass1State.getTracks().find((t) => path.resolve(t.path) === origPath);
      const origTags: Record<string, unknown> = trackRef
        ? {
            artist: trackRef.artist,
            album_artist: trackRef.album_artist,
            album: trackRef.album,
            title: trackRef.title,
            track_no: trackRef.track_no,
            disc_no: trackRef.disc_no,
            year: trackRef.year,
          }
        : {};

      if (isAppleDoubleName(origPath)) {
        skipped += 1;
        rbItems.push({
          id: nextItemId++,
          batch_id: batchId,
          track_id: w.track_id,
          finding_id: w.finding_id,
          proposal_id: w.proposal_id,
          original_path: origPath.replace(/\\/g, '/'),
          new_path: origPath.replace(/\\/g, '/'),
          original_tags: {},
          applied_tags: w.tags,
          stripped_mb_ids: {},
          writer_status: 'skipped_appledouble',
          file_moved: false,
          status: 'skipped',
          error_message: 'Skipped macOS AppleDouble file',
          executed_at: execAt,
          rolled_back_at: null,
        });
        continue;
      }

      if (fs.existsSync(origPath)) {
        const ext = path.extname(origPath).toLowerCase();
        const detected = detectMagicContainer(origPath);
        const expected = EXPECTED_MAGIC_BY_EXT[ext];
        if (detected && expected && !expected.has(detected)) {
          skipped += 1;
          rbItems.push({
            id: nextItemId++,
            batch_id: batchId,
            track_id: w.track_id,
            finding_id: w.finding_id,
            proposal_id: w.proposal_id,
            original_path: origPath.replace(/\\/g, '/'),
            new_path: origPath.replace(/\\/g, '/'),
            original_tags: origTags,
            applied_tags: w.tags,
            stripped_mb_ids: {},
            writer_status: 'skipped_format_mismatch',
            file_moved: false,
            status: 'skipped',
            error_message: `FORMAT_MISMATCH: extension ${ext} conflicts with container header '${detected}'`,
            executed_at: execAt,
            rolled_back_at: null,
          });
          continue;
        }
      } else if (!trackRef) {
        failed += 1;
        rbItems.push({
          id: nextItemId++,
          batch_id: batchId,
          track_id: w.track_id,
          finding_id: w.finding_id,
          proposal_id: w.proposal_id,
          original_path: origPath.replace(/\\/g, '/'),
          new_path: origPath.replace(/\\/g, '/'),
          original_tags: origTags,
          applied_tags: w.tags,
          stripped_mb_ids: {},
          writer_status: 'error',
          file_moved: false,
          status: 'error',
          error_message: `Audio file not found on disk: ${origPath}`,
          executed_at: execAt,
          rolled_back_at: null,
        });
        continue;
      }

      let finalPath = origPath;
      let fileMoved = false;
      try {
        if (relocateFiles && w.target_path && path.resolve(w.target_path) !== origPath && fs.existsSync(origPath)) {
          const dst = path.resolve(w.target_path);
          fs.mkdirSync(path.dirname(dst), {recursive: true});
          fs.renameSync(origPath, dst);
          finalPath = dst;
          fileMoved = true;
        }
        if (trackRef) {
          if (w.tags.artist !== undefined) trackRef.artist = (w.tags.artist as string | null) ?? null;
          if (w.tags.album_artist !== undefined) trackRef.album_artist = (w.tags.album_artist as string | null) ?? null;
          if (w.tags.album !== undefined) trackRef.album = (w.tags.album as string | null) ?? null;
          if (w.tags.title !== undefined) trackRef.title = (w.tags.title as string | null) ?? null;
          if (w.tags.track_no !== undefined) trackRef.track_no = (w.tags.track_no as number | null) ?? null;
          if (w.tags.disc_no !== undefined) trackRef.disc_no = (w.tags.disc_no as number | null) ?? null;
          if (w.tags.year !== undefined) trackRef.year = (w.tags.year as number | null) ?? null;
          trackRef.path = finalPath.replace(/\\/g, '/');
        }
        succeeded += 1;
        rbItems.push({
          id: nextItemId++,
          batch_id: batchId,
          track_id: w.track_id,
          finding_id: w.finding_id,
          proposal_id: w.proposal_id,
          original_path: origPath.replace(/\\/g, '/'),
          new_path: finalPath.replace(/\\/g, '/'),
          original_tags: origTags,
          applied_tags: w.tags,
          stripped_mb_ids: {},
          writer_status: 'ok',
          file_moved: fileMoved,
          status: 'completed',
          error_message: null,
          executed_at: execAt,
          rolled_back_at: null,
        });
      } catch (err) {
        failed += 1;
        rbItems.push({
          id: nextItemId++,
          batch_id: batchId,
          track_id: w.track_id,
          finding_id: w.finding_id,
          proposal_id: w.proposal_id,
          original_path: origPath.replace(/\\/g, '/'),
          new_path: origPath.replace(/\\/g, '/'),
          original_tags: origTags,
          applied_tags: w.tags,
          stripped_mb_ids: {},
          writer_status: 'error',
          file_moved: false,
          status: 'error',
          error_message: err instanceof Error ? err.message : 'Apply failed',
          executed_at: execAt,
          rolled_back_at: null,
        });
      }
    }

    if (succeeded > 0 && appliedProposalIds.length > 0) {
      pass2Store.setProposalStatus(appliedProposalIds, 'applied');
    }

    let jfRefreshStatus = 'skipped';
    if (succeeded > 0) {
      control4DirtyCount += succeeded;
      control4LastDirtyAt = new Date().toISOString();
      if (triggerJf) {
        if ((process.env.JELLYFIN_URL || '').trim() && (process.env.JELLYFIN_API_KEY || '').trim()) {
          try {
            const jfRes = await triggerJellyfinRefreshScope('music');
            jellyfinLastRefreshAt = jfRes.triggered_at;
            jfRefreshStatus = 'triggered';
          } catch (err) {
            jfRefreshStatus = `error: ${err instanceof Error ? err.message : 'refresh failed'}`;
          }
        } else {
          jfRefreshStatus = 'unconfigured';
        }
      }
    }

    const completedAt = new Date().toISOString();
    const status: MusicRollbackBatchRecord['status'] =
      failed === 0 && (succeeded > 0 || skipped > 0)
        ? 'completed'
        : failed > 0 && (succeeded > 0 || skipped > 0)
          ? 'completed_with_errors'
          : 'failed';

    const batch: MusicRollbackBatchRecord = {
      batch_id: batchId,
      job_id: jobId,
      created_at: now,
      started_at: now,
      completed_at: completedAt,
      rolled_back_at: null,
      description:
        (body.description || '').trim() ||
        `Music apply batch (${workEntries.length} track${workEntries.length === 1 ? '' : 's'})`,
      status,
      relocate_files: relocateFiles,
      total_items: workEntries.length,
      processed_items: workEntries.length,
      succeeded_items: succeeded,
      skipped_items: skipped,
      failed_items: failed,
      progress_pct: 100,
      trigger_jellyfin_refresh: triggerJf,
      jellyfin_refresh_status: jfRefreshStatus,
      finding_ids: body.finding_ids || [],
      proposal_ids: appliedProposalIds,
      error_message: failed > 0 ? `${failed} track(s) failed during apply` : null,
      items: rbItems,
    };

    batches.set(batchId, batch);
    batchByJobId.set(jobId, batch);
    res.json(batch);
  });

  // GET /api/music/jobs/:jobId
  app.get('/api/music/jobs/:jobId', (req: Request, res: Response) => {
    const batch = batchByJobId.get(String(req.params.jobId));
    if (!batch) {
      res.status(404).json({detail: 'Music apply job not found'});
      return;
    }
    res.json(batch);
  });

  // GET /api/music/rollback
  app.get('/api/music/rollback', (req: Request, res: Response) => {
    const limit = Math.max(1, Math.min(Number(req.query.limit || 50), 200));
    const list = Array.from(batches.values())
      .sort((a, b) => b.batch_id - a.batch_id)
      .slice(0, limit)
      .map((b) => ({...b, items: []}));
    res.json({items: list, total: batches.size});
  });

  // GET /api/music/rollback/:batchId
  app.get('/api/music/rollback/:batchId', (req: Request, res: Response) => {
    const id = Number(req.params.batchId);
    const batch = batches.get(id);
    if (!batch) {
      res.status(404).json({detail: 'Music rollback batch not found'});
      return;
    }
    res.json(batch);
  });

  // POST /api/music/rollback/:batchId
  app.post('/api/music/rollback/:batchId', (req: Request, res: Response) => {
    const id = Number(req.params.batchId);
    const batch = batches.get(id);
    if (!batch) {
      res.status(404).json({detail: 'Music rollback batch not found'});
      return;
    }
    if (batch.status === 'rolled_back') {
      res.status(400).json({detail: `Music rollback batch #${id} has already been rolled back`});
      return;
    }

    const allowedRoots = getAllowedRoots();
    const now = new Date().toISOString();
    let restored = 0;
    let failedRestores = 0;
    let restoredMoves = 0;

    for (const item of [...batch.items].reverse()) {
      if (item.status !== 'completed') continue;
      try {
        const curResolved = path.resolve(item.new_path);
        const origResolved = path.resolve(item.original_path);
        if (!isWithinAllowedRoots(curResolved, allowedRoots) || !isWithinAllowedRoots(origResolved, allowedRoots)) {
          throw new Error('Rollback path escapes configured music library roots');
        }
        if (curResolved !== origResolved && fs.existsSync(curResolved)) {
          fs.mkdirSync(path.dirname(origResolved), {recursive: true});
          fs.renameSync(curResolved, origResolved);
          restoredMoves += 1;
        }
        const trackRef = mmPass1State.getTracks().find((t) => path.resolve(t.path) === curResolved);
        if (trackRef) {
          trackRef.path = origResolved.replace(/\\/g, '/');
          if ('artist' in item.original_tags) trackRef.artist = (item.original_tags.artist as string | null) ?? null;
          if ('album_artist' in item.original_tags) trackRef.album_artist = (item.original_tags.album_artist as string | null) ?? null;
          if ('album' in item.original_tags) trackRef.album = (item.original_tags.album as string | null) ?? null;
          if ('title' in item.original_tags) trackRef.title = (item.original_tags.title as string | null) ?? null;
          if ('track_no' in item.original_tags) trackRef.track_no = (item.original_tags.track_no as number | null) ?? null;
          if ('disc_no' in item.original_tags) trackRef.disc_no = (item.original_tags.disc_no as number | null) ?? null;
          if ('year' in item.original_tags) trackRef.year = (item.original_tags.year as number | null) ?? null;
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

    let reopenedProposals = 0;
    if (failedRestores === 0) {
      batch.status = 'rolled_back';
      batch.rolled_back_at = now;
      if (batch.proposal_ids.length > 0) {
        reopenedProposals = pass2Store.setProposalStatus(batch.proposal_ids, 'approved');
      }
    } else {
      batch.status = 'completed_with_errors';
      batch.error_message = `${failedRestores} item(s) failed to restore`;
    }

    if (restored > 0) {
      control4DirtyCount += restored;
      control4LastDirtyAt = now;
    }

    res.json({
      batch,
      restored_items: restored,
      failed_restorations: failedRestores,
      restored_moves_count: restoredMoves,
      reopened_findings_count: 0,
      reopened_proposals_count: reopenedProposals,
    });
  });

  // GET /api/sync/status
  app.get('/api/sync/status', async (_req: Request, res: Response) => {
    const jfPoll = await pollJellyfinScanTask();
    const mounts = getMounts();
    const c4 = mounts.find((m) => m.label === 'control4');
    const latest = Array.from(batches.values()).sort((a, b) => b.batch_id - a.batch_id)[0];

    res.json({
      jellyfin_configured: jfPoll.configured,
      jellyfin_reachable: jfPoll.reachable,
      jellyfin_url_host: jfPoll.urlHost,
      jellyfin_music_lib_id: (process.env.JELLYFIN_MUSIC_LIB_ID || DEFAULT_JELLYFIN_MUSIC_LIB_ID).trim(),
      jellyfin_scan_state: jfPoll.state,
      jellyfin_scan_progress_pct: jfPoll.progressPct,
      jellyfin_last_refresh_at: jellyfinLastRefreshAt,
      jellyfin_error: jfPoll.error,
      control4_mount_present: Boolean(c4?.exists),
      control4_mount_writable: Boolean(c4?.writable),
      control4_smb_path: CONTROL4_SMB_PATH,
      control4_dirty: control4DirtyCount > 0,
      control4_dirty_count: control4DirtyCount,
      control4_last_dirty_at: control4LastDirtyAt,
      control4_last_ack_at: control4LastAckAt,
      last_batch_id: latest?.batch_id ?? null,
      last_batch_at: latest ? latest.completed_at || latest.started_at : null,
    });
  });

  // POST /api/sync/jellyfin/refresh?scope=music|movies|tv
  app.post('/api/sync/jellyfin/refresh', async (req: Request, res: Response) => {
    const rawScope = String(req.query.scope || 'music').toLowerCase();
    if (rawScope !== 'music' && rawScope !== 'movies' && rawScope !== 'tv') {
      res.status(400).json({detail: "scope must be one of 'music', 'movies', or 'tv'"});
      return;
    }
    try {
      const result = await triggerJellyfinRefreshScope(rawScope);
      jellyfinLastRefreshAt = result.triggered_at;
      res.json(result);
    } catch (err) {
      const status = (err as {statusCode?: number})?.statusCode || 502;
      res.status(status).json({detail: err instanceof Error ? err.message : 'Unable to reach Jellyfin server'});
    }
  });

  // POST /api/sync/jellyfin (legacy alias)
  app.post('/api/sync/jellyfin', async (_req: Request, res: Response) => {
    try {
      const result = await triggerJellyfinRefreshScope('music');
      jellyfinLastRefreshAt = result.triggered_at;
      res.json(result);
    } catch (err) {
      const status = (err as {statusCode?: number})?.statusCode || 502;
      res.status(status).json({detail: err instanceof Error ? err.message : 'Unable to reach Jellyfin server'});
    }
  });

  // POST /api/sync/control4/mark-scanned
  app.post('/api/sync/control4/mark-scanned', (_req: Request, res: Response) => {
    const now = new Date().toISOString();
    control4DirtyCount = 0;
    control4LastAckAt = now;
    res.json({
      ok: true,
      control4_dirty: false,
      control4_dirty_count: 0,
      control4_last_dirty_at: control4LastDirtyAt,
      control4_last_ack_at: now,
      control4_smb_path: CONTROL4_SMB_PATH,
      message: 'Control4 SMB dirty-state cleared. Composer Pro Media scan acknowledged.',
    });
  });
}
