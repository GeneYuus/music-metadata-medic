import express from 'express';
import fs from 'node:fs';
import fsp from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {registerMmPass1Routes} from './server-mm-pass1';
import {registerMmPass2Routes} from './server-mm-pass2';
import {registerMmPass3Routes} from './server-mm-pass3';
import {registerMmPass4Routes} from './server-mm-pass4';
import {registerMmPass5Routes} from './server-mm-pass5';
import {registerMmPass6Routes} from './server-mm-pass6';
import {registerPass2Routes} from './server-pass2';
import {registerPass3Routes} from './server-pass3';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

type IssueType = 'split_album' | 'missing_album_artist' | 'artist_duplicate';
type FilterType = 'all' | IssueType;
type ScanState = 'idle' | 'running' | 'completed' | 'failed';

interface MountStatus {
  label: string;
  path: string;
  exists: boolean;
  readable: boolean;
  writable: boolean;
  read_only_enforced: boolean;
}

interface ScanRunStatus {
  id: number | null;
  status: ScanState;
  started_at: string | null;
  completed_at: string | null;
  total_files: number;
  scanned_files: number;
  current_root: string | null;
  error_message: string | null;
}

interface TrackRecord {
  id: number;
  path: string;
  library_root: string;
  folder_path: string;
  format: string;
  artist: string | null;
  album_artist: string | null;
  album: string | null;
  title: string | null;
  track_no: number | null;
  disc_no: number | null;
  year: number | null;
  bitrate: number | null;
  mtime: number;
  file_size: number;
  issues: string[];
}

interface AlbumBlock {
  album_key: string;
  album: string;
  album_artist: string;
  library_root: string;
  folder_path: string;
  year: number | null;
  track_count: number;
  formats: string[];
  issue_types: IssueType[];
  issue_reasons: string[];
  distinct_album_artists: string[];
  distinct_artists: string[];
  tracks: TrackRecord[];
}

interface ArtistVariantCount {
  name: string;
  track_count: number;
}

interface ArtistChannel {
  artist_key: string;
  canonical_display: string;
  raw_variants: ArtistVariantCount[];
  variant_count: number;
  track_count: number;
  album_count: number;
  split_album_count: number;
  missing_album_artist_count: number;
  has_duplicate_variants: boolean;
  issue_types: IssueType[];
  albums: AlbumBlock[];
}

const SUPPORTED_EXTENSIONS = new Set([
  '.flac',
  '.mp3',
  '.m4a',
  '.aac',
  '.ogg',
  '.wma',
  '.dsf',
]);

const DEFAULT_ROOTS_SPEC = 'jellyfin=/music/jellyfin,control4=/music/control4';
const VALID_FILTERS = new Set<FilterType>([
  'all',
  'split_album',
  'artist_duplicate',
  'missing_album_artist',
]);

const GUEST_SPLIT_RE =
  /\s+(?:feat\.?|ft\.?|featuring|with|x|&)\s+|\s*[,;]\s*(?:feat\.?|ft\.?|featuring)\s+/i;
const GUEST_DETECT_RE = /(?:\b(?:feat\.?|ft\.?|featuring|with)\b|\s+x\s+)/i;

function parseConfiguredRoots(): Array<{label: string; rootPath: string}> {
  const spec = process.env.MUSIC_CURATOR_ROOTS || DEFAULT_ROOTS_SPEC;
  const roots: Array<{label: string; rootPath: string}> = [];
  for (const entry of spec.split(',')) {
    const cleaned = entry.trim();
    if (!cleaned) continue;
    const eqIdx = cleaned.indexOf('=');
    if (eqIdx > 0) {
      const label = cleaned.slice(0, eqIdx).trim() || 'library';
      const rootPath = cleaned.slice(eqIdx + 1).trim();
      if (rootPath) roots.push({label, rootPath});
    } else {
      roots.push({label: path.basename(cleaned) || 'library', rootPath: cleaned});
    }
  }
  return roots;
}

function getMountStatuses(): MountStatus[] {
  return parseConfiguredRoots().map(({label, rootPath}) => {
    let exists = false;
    let readable = false;
    let writable = false;
    try {
      const stat = fs.statSync(rootPath);
      exists = stat.isDirectory();
      if (exists) {
        fs.accessSync(rootPath, fs.constants.R_OK);
        readable = true;
        try {
          fs.accessSync(rootPath, fs.constants.W_OK);
          writable = true;
        } catch {
          writable = false;
        }
      }
    } catch {
      exists = false;
      readable = false;
      writable = false;
    }
    return {
      label,
      path: rootPath.replace(/\\/g, '/'),
      exists,
      readable,
      writable,
      read_only_enforced: !writable,
    };
  });
}

function normalizeSmartQuotes(val: string): string {
  return val
    .replace(/[\u2018\u2019]/g, "'")
    .replace(/[\u201c\u201d]/g, '"')
    .replace(/[\u2013\u2014]/g, '-');
}

function normalizeArtistKey(name: string | null): string {
  if (!name) return '';
  const cleaned = normalizeSmartQuotes(name).trim().toLowerCase();
  if (!cleaned) return '';
  if (/^ac\s*[/\\-]\s*dc$/.test(cleaned)) return 'acdc';
  let primary = cleaned.split(GUEST_SPLIT_RE)[0]?.trim() || cleaned;
  if (primary.startsWith('the ') && primary.length > 4) {
    primary = primary.slice(4).trim();
  }
  return primary
    .replace(/[^a-z0-9\s]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function normalizeAlbumKey(album: string | null): string {
  if (!album) return '';
  return normalizeSmartQuotes(album).trim().toLowerCase().replace(/\s+/g, ' ');
}

function isMissingOrNoisyAlbumArtist(
  albumArtist: string | null,
  artist: string | null,
): boolean {
  if (!albumArtist || !albumArtist.trim()) return true;
  if (
    artist &&
    albumArtist.trim() === artist.trim() &&
    GUEST_DETECT_RE.test(albumArtist)
  ) {
    return true;
  }
  return false;
}

// In-memory read-only scan cache for preview runtime (mirrors SQLite WAL schema)
let nextRunId = 1;
let latestScanRun: ScanRunStatus = {
  id: null,
  status: 'idle',
  started_at: null,
  completed_at: null,
  total_files: 0,
  scanned_files: 0,
  current_root: null,
  error_message: null,
};
let indexedTracks: TrackRecord[] = [];
let cachedChannels: ArtistChannel[] = [];
let cachedAlbums: AlbumBlock[] = [];
let cachedSummaryCounts = {
  split_albums_count: 0,
  duplicate_artist_groups_count: 0,
  duplicate_artist_variants_count: 0,
  missing_album_artist_count: 0,
};

async function walkReadOnly(
  label: string,
  rootPath: string,
): Promise<Array<{label: string; filePath: string}>> {
  const results: Array<{label: string; filePath: string}> = [];
  let rootResolved: string;
  try {
    const st = await fsp.stat(rootPath);
    if (!st.isDirectory()) return results;
    rootResolved = await fsp.realpath(rootPath);
  } catch {
    return results;
  }

  const stack = [rootResolved];
  while (stack.length > 0) {
    const dir = stack.pop()!;
    let entries: fs.Dirent[];
    try {
      entries = await fsp.readdir(dir, {withFileTypes: true});
    } catch {
      continue;
    }
    entries.sort((a, b) => a.name.localeCompare(b.name));
    for (const entry of entries) {
      if (entry.isSymbolicLink()) continue;
      const fullPath = path.resolve(dir, entry.name);
      if (
        fullPath !== rootResolved &&
        !fullPath.startsWith(rootResolved + path.sep)
      ) {
        continue;
      }
      if (entry.isDirectory()) {
        stack.push(fullPath);
      } else if (entry.isFile()) {
        if (
          entry.name.startsWith('._') ||
          entry.name.toLowerCase() === '.ds_store' ||
          entry.name.toLowerCase() === 'thumbs.db'
        ) {
          continue;
        }
        const ext = path.extname(entry.name).toLowerCase();
        if (SUPPORTED_EXTENSIONS.has(ext)) {
          results.push({label, filePath: fullPath});
        }
      }
    }
  }
  return results;
}

function buildAuditResults(tracks: TrackRecord[]): void {
  // 1. Missing Album Artist
  let missingCount = 0;
  const missingIds = new Set<number>();
  for (const t of tracks) {
    if (isMissingOrNoisyAlbumArtist(t.album_artist, t.artist)) {
      missingCount += 1;
      missingIds.add(t.id);
    }
  }

  // 2. Artist Micro-Duplicates
  const dupMap = new Map<string, Map<string, number>>();
  for (const t of tracks) {
    const seen = new Set<string>();
    if (t.album_artist && t.album_artist.trim()) seen.add(t.album_artist);
    if (t.artist && t.artist.trim()) seen.add(t.artist);
    for (const raw of seen) {
      const key = normalizeArtistKey(raw);
      if (!key) continue;
      if (!dupMap.has(key)) dupMap.set(key, new Map());
      const counts = dupMap.get(key)!;
      counts.set(raw, (counts.get(raw) || 0) + 1);
    }
  }

  const duplicateArtists = new Map<string, ArtistVariantCount[]>();
  let dupVariantsTotal = 0;
  for (const [key, variants] of dupMap.entries()) {
    if (variants.size > 1) {
      const sorted = Array.from(variants.entries())
        .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
        .map(([name, track_count]) => ({name, track_count}));
      duplicateArtists.set(key, sorted);
      dupVariantsTotal += sorted.length;
    }
  }

  // 3. Album grouping & Split Albums
  const albumGroups = new Map<string, TrackRecord[]>();
  for (const t of tracks) {
    const albNorm =
      normalizeAlbumKey(t.album) || `__untagged__::${t.folder_path}`;
    const key = `${t.library_root}::${albNorm}`;
    if (!albumGroups.has(key)) albumGroups.set(key, []);
    albumGroups.get(key)!.push(t);
  }

  const blocks: AlbumBlock[] = [];
  const albumsByArtistKey = new Map<string, AlbumBlock[]>();
  const artistTrackCounts = new Map<string, number>();
  const artistMissingCounts = new Map<string, number>();
  let splitCount = 0;

  for (const [albumKey, group] of albumGroups.entries()) {
    const distinctAA = Array.from(
      new Set(group.map((t) => (t.album_artist || '').trim() || '(missing)')),
    ).sort();
    const distinctArtists = Array.from(
      new Set(
        group
          .map((t) => (t.artist || '').trim())
          .filter((v): v is string => Boolean(v)),
      ),
    ).sort();

    const issueTypes = new Set<IssueType>();
    const issueReasons: string[] = [];

    const hasAlbumTag = Boolean(group[0]?.album);
    const isSplit =
      hasAlbumTag && (group.length <= 2 || distinctAA.length > 1);
    if (isSplit) {
      splitCount += 1;
      issueTypes.add('split_album');
      if (group.length <= 2) {
        issueReasons.push(
          `Fragmented album with only ${group.length} track${group.length === 1 ? '' : 's'}`,
        );
      }
      if (distinctAA.length > 1) {
        issueReasons.push(
          `Shared album title across ${distinctAA.length} differing Album Artist values`,
        );
      }
    }

    let hasMissing = false;
    let hasDup = false;
    const formats = new Set<string>();

    for (const t of group) {
      const tIssues: string[] = [];
      if (isSplit) tIssues.push('split_album');
      if (missingIds.has(t.id)) {
        tIssues.push('missing_album_artist');
        hasMissing = true;
      }
      const primaryKey =
        normalizeArtistKey(t.album_artist || t.artist || 'Unknown Artist') ||
        'unknown';
      if (duplicateArtists.has(primaryKey)) {
        tIssues.push('artist_duplicate');
        hasDup = true;
      }
      t.issues = tIssues;
      formats.add(t.format);
      artistTrackCounts.set(
        primaryKey,
        (artistTrackCounts.get(primaryKey) || 0) + 1,
      );
      if (missingIds.has(t.id)) {
        artistMissingCounts.set(
          primaryKey,
          (artistMissingCounts.get(primaryKey) || 0) + 1,
        );
      }
    }

    if (hasMissing) {
      issueTypes.add('missing_album_artist');
      issueReasons.push('One or more tracks lack a clean Album Artist tag');
    }
    if (hasDup) {
      issueTypes.add('artist_duplicate');
      issueReasons.push('Associated artist has multiple spelling/token variants');
    }

    const years = group
      .map((t) => t.year)
      .filter((y): y is number => y !== null);
    const nonMissingAA = distinctAA.filter((a) => a !== '(missing)');
    const displayAA =
      nonMissingAA.length === 1
        ? nonMissingAA[0]
        : nonMissingAA.length > 1
          ? 'Multiple Album Artists'
          : distinctArtists[0] || '(Missing Album Artist)';

    const block: AlbumBlock = {
      album_key: albumKey,
      album: group[0].album || path.basename(group[0].folder_path) || '(Untitled Album)',
      album_artist: displayAA,
      library_root: group[0].library_root,
      folder_path: group[0].folder_path,
      year: years.length > 0 ? Math.min(...years) : null,
      track_count: group.length,
      formats: Array.from(formats).sort(),
      issue_types: Array.from(issueTypes).sort(),
      issue_reasons: issueReasons,
      distinct_album_artists: distinctAA,
      distinct_artists: distinctArtists,
      tracks: group,
    };
    blocks.push(block);

    const anchor = nonMissingAA[0] || distinctArtists[0] || 'Unknown Artist';
    const anchorKey = normalizeArtistKey(anchor) || 'unknown';
    if (!albumsByArtistKey.has(anchorKey)) albumsByArtistKey.set(anchorKey, []);
    albumsByArtistKey.get(anchorKey)!.push(block);
  }

  const allArtistKeys = new Set<string>([
    ...albumsByArtistKey.keys(),
    ...duplicateArtists.keys(),
  ]);
  const channels: ArtistChannel[] = [];
  for (const key of Array.from(allArtistKeys).sort()) {
    const variants =
      duplicateArtists.get(key) ||
      Array.from(dupMap.get(key)?.entries() || [])
        .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
        .map(([name, track_count]) => ({name, track_count}));
    const canonicalDisplay = variants[0]?.name || 'Unknown Artist';
    const chAlbums = (albumsByArtistKey.get(key) || []).sort(
      (a, b) =>
        (a.issue_types.length > 0 ? 0 : 1) -
          (b.issue_types.length > 0 ? 0 : 1) ||
        a.album.localeCompare(b.album),
    );
    const chSplitCount = chAlbums.filter((b) =>
      b.issue_types.includes('split_album'),
    ).length;
    const chMissingCount = artistMissingCounts.get(key) || 0;
    const hasDups = variants.length > 1 || duplicateArtists.has(key);
    const chIssues = new Set<IssueType>();
    if (chSplitCount > 0) chIssues.add('split_album');
    if (hasDups) chIssues.add('artist_duplicate');
    if (chMissingCount > 0) chIssues.add('missing_album_artist');

    channels.push({
      artist_key: key,
      canonical_display: canonicalDisplay,
      raw_variants: variants,
      variant_count: variants.length,
      track_count:
        artistTrackCounts.get(key) ||
        chAlbums.reduce((sum, b) => sum + b.track_count, 0),
      album_count: chAlbums.length,
      split_album_count: chSplitCount,
      missing_album_artist_count: chMissingCount,
      has_duplicate_variants: hasDups,
      issue_types: Array.from(chIssues).sort(),
      albums: chAlbums,
    });
  }

  channels.sort(
    (a, b) =>
      (a.issue_types.length > 0 ? 0 : 1) -
        (b.issue_types.length > 0 ? 0 : 1) ||
      b.issue_types.length - a.issue_types.length ||
      b.split_album_count - a.split_album_count ||
      a.canonical_display.localeCompare(b.canonical_display),
  );
  blocks.sort(
    (a, b) =>
      (a.issue_types.length > 0 ? 0 : 1) -
        (b.issue_types.length > 0 ? 0 : 1) ||
      b.issue_types.length - a.issue_types.length ||
      a.album.localeCompare(b.album),
  );

  cachedChannels = channels;
  cachedAlbums = blocks;
  cachedSummaryCounts = {
    split_albums_count: splitCount,
    duplicate_artist_groups_count: duplicateArtists.size,
    duplicate_artist_variants_count: dupVariantsTotal,
    missing_album_artist_count: missingCount,
  };
}

async function runReadOnlyPreviewScan(runId: number): Promise<void> {
  try {
    const roots = parseConfiguredRoots();
    const discovered: Array<{label: string; filePath: string}> = [];
    for (const root of roots) {
      const files = await walkReadOnly(root.label, root.rootPath);
      discovered.push(...files);
    }

    latestScanRun.total_files = discovered.length;
    latestScanRun.current_root = discovered[0]?.label ?? null;

    const tracks: TrackRecord[] = [];
    for (let i = 0; i < discovered.length; i += 1) {
      const item = discovered[i];
      const st = await fsp.stat(item.filePath);
      const ext = path.extname(item.filePath).slice(1).toUpperCase();
      const folderPath = path.dirname(item.filePath).replace(/\\/g, '/');
      const albumFolder = path.basename(folderPath) || null;
      const artistFolder = path.basename(path.dirname(folderPath)) || null;
      const titleBase = path.basename(item.filePath, path.extname(item.filePath));

      tracks.push({
        id: i + 1,
        path: item.filePath.replace(/\\/g, '/'),
        library_root: item.label,
        folder_path: folderPath,
        format: ext,
        artist: artistFolder,
        album_artist: null,
        album: albumFolder,
        title: titleBase,
        track_no: null,
        disc_no: null,
        year: null,
        bitrate: null,
        mtime: st.mtimeMs / 1000,
        file_size: st.size,
        issues: [],
      });

      latestScanRun.scanned_files = i + 1;
      latestScanRun.current_root = item.label;
    }

    indexedTracks = tracks;
    buildAuditResults(tracks);

    latestScanRun = {
      ...latestScanRun,
      id: runId,
      status: 'completed',
      completed_at: new Date().toISOString(),
      total_files: discovered.length,
      scanned_files: discovered.length,
      current_root: null,
      error_message: null,
    };
  } catch (err) {
    latestScanRun = {
      ...latestScanRun,
      id: runId,
      status: 'failed',
      completed_at: new Date().toISOString(),
      current_root: null,
      error_message: err instanceof Error ? err.message : 'Scan failed',
    };
  }
}

async function startServer(): Promise<void> {
  const app = express();
  app.use(express.json({limit: '64kb'}));

  app.get('/api/health', (_req, res) => {
    const mounts = getMountStatuses();
    res.json({
      status: 'ok',
      service: 'media-medic',
      app_name: process.env.APP_NAME || 'Media Medic',
      short_name: process.env.APP_SHORT || 'MM',
      pass_stage: 'mm-pass-1',
      mode: mounts.some((m) => m.writable) ? 'read-write' : 'read-only',
      db_mode: 'wal',
      mounts,
    });
  });

  const mmPass1State = registerMmPass1Routes(app);
  registerMmPass2Routes(app, mmPass1State);

  app.post('/api/scan', (_req, res) => {
    if (latestScanRun.status === 'running') {
      res.status(202).json(latestScanRun);
      return;
    }
    const runId = nextRunId++;
    latestScanRun = {
      id: runId,
      status: 'running',
      started_at: new Date().toISOString(),
      completed_at: null,
      total_files: 0,
      scanned_files: 0,
      current_root: null,
      error_message: null,
    };
    void runReadOnlyPreviewScan(runId);
    res.status(202).json(latestScanRun);
  });

  app.get('/api/scan/status', (_req, res) => {
    res.json(latestScanRun);
  });

  app.get('/api/audit/summary', (_req, res) => {
    const mounts = getMountStatuses();
    res.json({
      mode: mounts.some((m) => m.writable) ? 'read-write' : 'read-only',
      total_tracks: indexedTracks.length,
      total_artists: cachedChannels.length,
      total_albums: cachedAlbums.length,
      split_albums_count: cachedSummaryCounts.split_albums_count,
      duplicate_artist_groups_count:
        cachedSummaryCounts.duplicate_artist_groups_count,
      duplicate_artist_variants_count:
        cachedSummaryCounts.duplicate_artist_variants_count,
      missing_album_artist_count:
        cachedSummaryCounts.missing_album_artist_count,
      last_scan_run: latestScanRun.id !== null ? latestScanRun : null,
      mounts,
    });
  });

  app.get('/api/audit/artists', (req, res) => {
    const rawFilter =
      typeof req.query.filter === 'string' ? req.query.filter : 'all';
    const filter: FilterType = VALID_FILTERS.has(rawFilter as FilterType)
      ? (rawFilter as FilterType)
      : 'all';
    const q =
      typeof req.query.q === 'string' ? req.query.q.slice(0, 200) : '';
    const qNorm = q.trim().toLowerCase();

    let items = cachedChannels;
    if (filter !== 'all') {
      items = items.filter((ch) => ch.issue_types.includes(filter));
    }
    if (qNorm) {
      items = items.filter(
        (ch) =>
          ch.canonical_display.toLowerCase().includes(qNorm) ||
          ch.raw_variants.some((v) => v.name.toLowerCase().includes(qNorm)) ||
          ch.albums.some(
            (alb) =>
              alb.album.toLowerCase().includes(qNorm) ||
              alb.folder_path.toLowerCase().includes(qNorm),
          ),
      );
    }
    res.json({items, total: items.length, filter, query: q});
  });

  app.get('/api/audit/albums', (req, res) => {
    const rawFilter =
      typeof req.query.filter === 'string' ? req.query.filter : 'all';
    const filter: FilterType = VALID_FILTERS.has(rawFilter as FilterType)
      ? (rawFilter as FilterType)
      : 'all';
    const q =
      typeof req.query.q === 'string' ? req.query.q.slice(0, 200) : '';
    const qNorm = q.trim().toLowerCase();

    let items = cachedAlbums;
    if (filter !== 'all') {
      items = items.filter((b) => b.issue_types.includes(filter));
    }
    if (qNorm) {
      items = items.filter(
        (b) =>
          b.album.toLowerCase().includes(qNorm) ||
          b.album_artist.toLowerCase().includes(qNorm) ||
          b.folder_path.toLowerCase().includes(qNorm) ||
          b.tracks.some(
            (t) =>
              (t.artist || '').toLowerCase().includes(qNorm) ||
              (t.title || '').toLowerCase().includes(qNorm) ||
              t.path.toLowerCase().includes(qNorm),
          ),
      );
    }
    res.json({items, total: items.length, filter, query: q});
  });

  const pass2Store = registerPass2Routes(
    app,
    () => indexedTracks,
    () => latestScanRun.id,
    () =>
      Object.fromEntries(
        parseConfiguredRoots().map((r) => [r.label, r.rootPath.replace(/\\/g, '/')]),
      ),
  );

  registerMmPass3Routes(app, mmPass1State, pass2Store, getMountStatuses);
  const pass4Store = registerMmPass4Routes(app);
  registerMmPass5Routes(app, pass4Store);
  registerMmPass6Routes(app, pass4Store);
  registerPass3Routes(app, pass2Store, getMountStatuses);

  const isProd = process.env.NODE_ENV === 'production';
  if (!isProd) {
    const {createServer: createViteServer} = await import('vite');
    const vite = await createViteServer({
      server: {middlewareMode: true},
      appType: 'spa',
    });
    app.use(vite.middlewares);
  } else {
    const distDir = path.resolve(__dirname, 'dist');
    app.use(express.static(distDir));
    app.get('*', (req, res) => {
      if (req.path.startsWith('/api/')) {
        res.status(404).json({detail: 'Not Found'});
        return;
      }
      res.sendFile(path.join(distDir, 'index.html'));
    });
  }

  const port = Number(process.env.PORT || 3000);
  app.listen(port, '0.0.0.0', () => {
    console.log(`MM — Media Medic preview server listening on http://0.0.0.0:${port}`);
  });
}

void startServer();
