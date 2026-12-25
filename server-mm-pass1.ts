import type {Express, Request, Response} from 'express';
import fs from 'node:fs';
import fsp from 'node:fs/promises';
import path from 'node:path';

export type FolderRole =
  | 'ROOT_CONTAINER'
  | 'ARTIST_CONTAINER'
  | 'BOX_SET_ROOT'
  | 'DISC_SUBFOLDER'
  | 'ALBUM_ROOT'
  | 'DUMP_OR_SINGLES_CONTAINER';

export interface MusicFolderRecord {
  id: number;
  rel_path: string;
  abs_path: string;
  folder_name: string;
  parent_rel_path: string | null;
  cluster_root_rel_path: string | null;
  role: FolderRole;
  parsed_artist: string | null;
  parsed_album: string | null;
  parsed_year: number | null;
  catalog_id: string | null;
  disc_no: number | null;
  direct_track_count: number;
  total_track_count: number;
  disc_count: number;
  appledouble_count: number;
  appledouble_files?: string[];
  cohesion_status: string;
  cohesion_notes: string[];
  scanned_at: string;
}

export interface MusicPreviewTrack {
  id: number;
  folder_id: number;
  folder_rel_path: string;
  cluster_root_rel_path: string | null;
  path: string;
  filename: string;
  artist: string | null;
  album_artist: string | null;
  album: string | null;
  title: string | null;
  track_no: number | null;
  disc_no: number | null;
  year: number | null;
}

export interface MmPass1State {
  getFolders: () => MusicFolderRecord[];
  getTracks: () => MusicPreviewTrack[];
}

const AUDIO_EXTS = new Set([
  '.flac',
  '.mp3',
  '.m4a',
  '.aac',
  '.ogg',
  '.wma',
  '.dsf',
  '.wav',
  '.aiff',
  '.alac',
]);
const JUNK_NAMES = new Set(['.ds_store', 'thumbs.db', 'desktop.ini']);

const DISC_SUBFOLDER_RE =
  /^(?:Disc|CD|Disk|Volume|Vol\.?|Plate|Side)\s*(\d+|[A-Z])(?:\b|[\s\-_.:])/i;
const BOX_SET_MARKER_RE =
  /\b(?:complete\b.*\brecordings|box\s*set|anthology|complete\s+(?:albums|works|studio|sessions|collection))\b/i;
const DUMP_CONTAINER_RE =
  /(?:^|[\s\-_(/])(?:singles|randoms|loose|unsorted|og\s*files|bounced|demos)(?:$|[\s\-_)/])/i;
const ZERO_WIDTH_RE = /[\u200b\u200c\u200d\u200e\u200f\ufeff]/g;
const CAT_PAREN_RE = /^\(\s*([A-Z]{2,6}\s*\d+[A-Z]?)\s*\)\s*-?\s*/i;
const CAT_BRACKET_RE = /^\[\s*([A-Z]{2,6}\s*\d+[A-Z]?)\s*\]\s*-?\s*/i;
const CAT_HDTT_RE = /^(HDTT\d+)\s*-?\s*/i;
const LEADING_FULL_DATE_RE = /^((?:19|20)\d{2})[.\-]\d{2}[.\-]\d{2}\s*-\s*/;
const LEADING_YEAR_RE = /^((?:19|20)\d{2})\s*-\s*/;
const BRACKET_FORMAT_RE =
  /\s*\[(?:FLAC|VINYL-FLAC|WEB-FLAC|CD-FLAC[^\]]*|DSF|SACD[^\]]*|SA-CD[^\]]*|24-\d+|16-\d+|MP3[^\]]*|ALAC|WAV|HI-?RES[^\]]*|HDTracks[^\]]*|WEB|VINYL|CD)\]\s*/gi;
const PAREN_FORMAT_RE =
  /\s*\((?:DVD-A[^)]*|SACD[^)]*|SA-CD[^)]*|AIRAC-\d+|Remastered\s*\d{4}|Remaster(?:ed)?|Lossless|OFFICIAL|FLAC[^)]*|VINYL[^)]*|HDTracks[^)]*|24-\d+|16-\d+|DSD\d*[^)]*)\)\s*/gi;
const TRAILING_CODEC_RE =
  /(?:-(?:DSF|FLAC|WAV)-\d+k-\d+b|\s+HDTracks\s*\d+-\d+)\s*$/i;
const TRAILING_YEAR_RE = /\s*[\(\[]\s*((?:19|20)\d{2})\s*[\)\]]\s*$/;

const NON_ARTIST_PARENTS = new Set([
  'various artists',
  'various',
  'va',
  'compilations',
  'soundtracks',
  'singles',
  'randoms',
  'loose',
  'unsorted',
  'og files',
  'bounced',
  'demos',
  'music',
  'jellyfin',
]);

function isAppleDoubleOrJunk(filename: string): boolean {
  if (!filename) return true;
  if (filename.startsWith('._')) return true;
  return JUNK_NAMES.has(filename.toLowerCase());
}

function extractDiscNumber(name: string): number | null {
  const m = DISC_SUBFOLDER_RE.exec(name.trim());
  if (!m) return null;
  const tok = m[1].toUpperCase();
  if (/^\d+$/.test(tok)) {
    const n = Number(tok);
    return n > 0 ? n : null;
  }
  if (tok.length === 1 && tok >= 'A' && tok <= 'Z') {
    return tok.charCodeAt(0) - 65 + 1;
  }
  return null;
}

function normalizeText(raw: string): string {
  return raw
    .replace(ZERO_WIDTH_RE, '')
    .replace(/[\u2013\u2014\u2212]/g, '-')
    .replace(/\s+/g, ' ')
    .trim();
}

function stripFormatSuffixes(input: string): string {
  let cleaned = input;
  let prev = '';
  while (prev !== cleaned) {
    prev = cleaned;
    cleaned = cleaned
      .replace(TRAILING_CODEC_RE, '')
      .replace(BRACKET_FORMAT_RE, ' ')
      .replace(PAREN_FORMAT_RE, ' ')
      .replace(/\s+/g, ' ')
      .replace(/^[\s\-_]+|[\s\-_]+$/g, '');
  }
  return cleaned;
}

function resolveMusicRoot(): string {
  const explicit = (process.env.MUSIC_ROOT || '').trim();
  if (explicit) return explicit;
  if (fs.existsSync('/media/music')) return '/media/music';
  if (fs.existsSync('/music/jellyfin')) return '/music/jellyfin';
  return '/media/music';
}

function inspectRoot(rootPath: string) {
  let exists = false;
  let readable = false;
  let writable = false;
  let freeGb: number | null = null;
  let totalGb: number | null = null;
  try {
    const st = fs.statSync(rootPath);
    exists = st.isDirectory();
    if (exists) {
      fs.accessSync(rootPath, fs.constants.R_OK);
      readable = true;
      try {
        fs.accessSync(rootPath, fs.constants.W_OK);
        writable = true;
      } catch {
        writable = false;
      }
      if (typeof fs.statfsSync === 'function') {
        const sfs = fs.statfsSync(rootPath);
        const freeBytes = Number(sfs.bavail) * Number(sfs.bsize);
        const totalBytes = Number(sfs.blocks) * Number(sfs.bsize);
        freeGb = Math.round((freeBytes / 1024 ** 3) * 100) / 100;
        totalGb = Math.round((totalBytes / 1024 ** 3) * 100) / 100;
      }
    }
  } catch {
    exists = false;
  }
  return {
    path: rootPath.replace(/\\/g, '/'),
    exists,
    readable,
    writable,
    free_space_gb: freeGb,
    total_space_gb: totalGb,
  };
}

function findBinaryOnPath(binName: string): {available: boolean; path: string | null} {
  const envPath = process.env.PATH || '';
  for (const dir of envPath.split(path.delimiter)) {
    if (!dir) continue;
    const candidate = path.join(dir, binName);
    try {
      fs.accessSync(candidate, fs.constants.X_OK);
      return {available: true, path: candidate};
    } catch {
      // continue
    }
  }
  return {available: false, path: null};
}

function extractUrlHost(raw: string): string | null {
  try {
    const parsed = new URL(raw.trim().replace(/\/+$/, ''));
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null;
    return parsed.host;
  } catch {
    return null;
  }
}

async function probeService(
  kind: 'jellyfin' | 'radarr' | 'sonarr',
  rawUrl: string,
  apiKey: string,
  musicLibId?: string,
) {
  const host = extractUrlHost(rawUrl);
  const envLabel = kind.toUpperCase();
  if (!host || !apiKey) {
    return {
      configured: false,
      reachable: false,
      url_host: host,
      ...(kind === 'jellyfin' ? {music_library_id: musicLibId} : {}),
      status: 'unconfigured' as const,
      detail: `Set ${envLabel}_URL and ${envLabel}_API_KEY in .env`,
    };
  }

  const base = rawUrl.trim().replace(/\/+$/, '');
  const endpoint =
    kind === 'jellyfin' ? `${base}/System/Info` : `${base}/api/v3/system/status`;
  const headers: Record<string, string> =
    kind === 'jellyfin'
      ? {Authorization: `MediaBrowser Token="${apiKey}"`, Accept: 'application/json'}
      : {'X-Api-Key': apiKey, Accept: 'application/json'};

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 2000);
  try {
    const resp = await fetch(endpoint, {headers, signal: controller.signal});
    if (resp.ok) {
      const data = (await resp.json().catch(() => ({}))) as Record<string, unknown>;
      const ver =
        kind === 'jellyfin'
          ? typeof data.Version === 'string'
            ? data.Version
            : null
          : typeof data.version === 'string'
            ? data.version
            : null;
      const label = kind === 'jellyfin' ? 'Jellyfin' : kind === 'radarr' ? 'Radarr' : 'Sonarr';
      return {
        configured: true,
        reachable: true,
        url_host: host,
        ...(kind === 'jellyfin' ? {music_library_id: musicLibId} : {}),
        status: 'connected' as const,
        detail: ver ? `${label} ${ver}` : 'Connected',
      };
    }
    return {
      configured: true,
      reachable: false,
      url_host: host,
      ...(kind === 'jellyfin' ? {music_library_id: musicLibId} : {}),
      status: 'unreachable' as const,
      detail: `HTTP ${resp.status}`,
    };
  } catch {
    return {
      configured: true,
      reachable: false,
      url_host: host,
      ...(kind === 'jellyfin' ? {music_library_id: musicLibId} : {}),
      status: 'unreachable' as const,
      detail: 'Connection failed',
    };
  } finally {
    clearTimeout(timer);
  }
}

function parseFolderMeta(
  relPath: string,
  role: FolderRole,
  parentRole: FolderRole | null,
  parentMeta: {
    artist: string | null;
    album: string | null;
    year: number | null;
    catalog_id: string | null;
  } | null,
) {
  const parts = relPath
    .split('/')
    .filter((p) => p && p !== '.');
  if (role === 'ROOT_CONTAINER' || parts.length === 0) {
    return {artist: null, album: null, year: null, catalog_id: null, disc_no: null};
  }
  const rawName = parts[parts.length - 1];
  const normalized = normalizeText(rawName);

  if (role === 'DISC_SUBFOLDER') {
    return {
      artist: parentMeta?.artist ?? null,
      album: parentMeta?.album ?? null,
      year: parentMeta?.year ?? null,
      catalog_id: parentMeta?.catalog_id ?? null,
      disc_no: extractDiscNumber(normalized),
    };
  }
  if (role === 'ARTIST_CONTAINER') {
    const clean = stripFormatSuffixes(normalized) || normalized;
    return {artist: clean, album: null, year: null, catalog_id: null, disc_no: null};
  }
  if (role === 'DUMP_OR_SINGLES_CONTAINER') {
    return {artist: null, album: null, year: null, catalog_id: null, disc_no: null};
  }

  let work = normalized;
  let catalogId: string | null = null;
  for (const re of [CAT_PAREN_RE, CAT_BRACKET_RE, CAT_HDTT_RE]) {
    const m = re.exec(work);
    if (m) {
      catalogId = m[1].replace(/\s+/g, ' ').trim().toUpperCase();
      work = work.slice(m[0].length).trim();
      break;
    }
  }

  let year: number | null = null;
  for (const re of [LEADING_FULL_DATE_RE, LEADING_YEAR_RE]) {
    const m = re.exec(work);
    if (m) {
      year = Number(m[1]);
      work = work.slice(m[0].length).trim();
      break;
    }
  }

  work = stripFormatSuffixes(work);
  const trailingMatch = TRAILING_YEAR_RE.exec(work);
  if (trailingMatch) {
    if (year === null) year = Number(trailingMatch[1]);
    work = work.slice(0, trailingMatch.index).replace(/[\s\-_]+$/, '');
  }
  work = stripFormatSuffixes(work);

  const parentName = parts.length >= 2 ? parts[parts.length - 2] : null;
  const parentValid =
    parentName !== null && !NON_ARTIST_PARENTS.has(normalizeText(parentName).toLowerCase());
  const parentArtist =
    (parentRole === 'ARTIST_CONTAINER' || (parentRole === null && parentValid)) && parentValid
      ? parentMeta?.artist || stripFormatSuffixes(normalizeText(parentName!))
      : null;

  let artist: string | null = null;
  let album: string | null = null;
  const splitIdx = work.indexOf(' - ');
  if (splitIdx !== -1) {
    const left = work.slice(0, splitIdx).trim();
    const right = work.slice(splitIdx + 3).trim();
    if (parentArtist) {
      if (left.toLowerCase() === parentArtist.toLowerCase()) {
        artist = parentArtist;
        album = right || left;
      } else {
        artist = parentArtist;
        album = work;
      }
    } else {
      artist = left || null;
      album = right || null;
    }
  } else {
    album = work || null;
    if (parentArtist) artist = parentArtist;
  }

  return {artist, album, year, catalog_id: catalogId, disc_no: null};
}

export function registerMmPass1Routes(app: Express): MmPass1State {
  let cachedFolders: MusicFolderRecord[] = [];
  let cachedTracks: MusicPreviewTrack[] = [];
  let cachedRoleCounts: Record<string, number> = {};

  app.get('/api/system/info', async (_req: Request, res: Response) => {
    const musicRoot = resolveMusicRoot();
    const moviesRoot = (process.env.MOVIES_ROOT || '/media/movies').trim();
    const tvRoot = (process.env.TV_ROOT || '/media/tv').trim();
    const stagingRoot = (process.env.STAGING_ROOT || '/staging').trim();

    const roots = {
      music: inspectRoot(musicRoot),
      movies: inspectRoot(moviesRoot),
      tv: inspectRoot(tvRoot),
      staging: inspectRoot(stagingRoot),
    };

    const jfLibId = (
      process.env.JELLYFIN_MUSIC_LIB_ID || '7e64e319657a9516ec78490da03edccb'
    ).trim();

    const [jellyfin, radarr, sonarr] = await Promise.all([
      probeService(
        'jellyfin',
        process.env.JELLYFIN_URL || 'http://jellyfin:8096',
        (process.env.JELLYFIN_API_KEY || '').trim(),
        jfLibId,
      ),
      probeService(
        'radarr',
        process.env.RADARR_URL || 'http://radarr:7878',
        (process.env.RADARR_API_KEY || '').trim(),
      ),
      probeService(
        'sonarr',
        process.env.SONARR_URL || 'http://sonarr:8989',
        (process.env.SONARR_API_KEY || '').trim(),
      ),
    ]);

    res.json({
      app_name: process.env.APP_NAME || 'Media Medic',
      short_name: process.env.APP_SHORT || 'MM',
      version: '1.0.0-pass1',
      roots,
      free_space_gb: {
        music: roots.music.free_space_gb,
        movies: roots.movies.free_space_gb,
        tv: roots.tv.free_space_gb,
        staging: roots.staging.free_space_gb,
      },
      defaults: {
        relocate_files: (process.env.RELOCATE_FILES_DEFAULT || 'false').toLowerCase() === 'true',
        external_enrichment:
          (process.env.EXTERNAL_ENRICHMENT_DEFAULT || 'false').toLowerCase() === 'true',
        arr_auto_remux_on_import:
          (process.env.ARR_AUTO_REMUX_ON_IMPORT || 'false').toLowerCase() === 'true',
        min_free_space_multiplier: Number(process.env.MIN_FREE_SPACE_MULTIPLIER || '1.15') || 1.15,
      },
      binaries: {
        ffmpeg: findBinaryOnPath('ffmpeg'),
        ffprobe: findBinaryOnPath('ffprobe'),
      },
      integrations: {jellyfin, radarr, sonarr},
    });
  });

  app.post('/api/music/scan', async (_req: Request, res: Response) => {
    const musicRoot = resolveMusicRoot();
    const scannedAt = new Date().toISOString();

    let rootResolved: string;
    try {
      const st = await fsp.stat(musicRoot);
      if (!st.isDirectory()) throw new Error('Not a dir');
      rootResolved = await fsp.realpath(musicRoot);
    } catch {
      cachedFolders = [];
      cachedTracks = [];
      cachedRoleCounts = {};
      res.json({
        status: 'completed',
        music_root: musicRoot.replace(/\\/g, '/'),
        root_exists: false,
        folders_scanned: 0,
        tracks_indexed: 0,
        appledouble_ignored: 0,
        role_counts: {},
        scanned_at: scannedAt,
      });
      return;
    }

    interface RawDir {
      relPath: string;
      absPath: string;
      folderName: string;
      parentRelPath: string | null;
      directAudio: string[];
      appleDoubleCount: number;
      appleDoubleFiles: string[];
      childRelPaths: string[];
    }

    const rawMap = new Map<string, RawDir>();
    const stack: string[] = [rootResolved];

    while (stack.length > 0) {
      const dir = stack.pop()!;
      const relRaw = path.relative(rootResolved, dir).replace(/\\/g, '/');
      const relPath = relRaw === '' ? '.' : relRaw;
      const parentRelPath =
        relPath === '.'
          ? null
          : relPath.includes('/')
            ? relPath.slice(0, relPath.lastIndexOf('/'))
            : '.';

      let entries: fs.Dirent[] = [];
      try {
        entries = await fsp.readdir(dir, {withFileTypes: true});
      } catch {
        continue;
      }
      entries.sort((a, b) => a.name.localeCompare(b.name));

      const directAudio: string[] = [];
      let appleDoubleCount = 0;
      const appleDoubleFiles: string[] = [];
      const childRelPaths: string[] = [];

      for (const entry of entries) {
        if (entry.isSymbolicLink()) continue;
        const full = path.resolve(dir, entry.name);
        if (full !== rootResolved && !full.startsWith(rootResolved + path.sep)) continue;

        if (entry.isDirectory()) {
          if (entry.name.startsWith('.') || entry.name === '@eaDir') continue;
          const childRel = relPath === '.' ? entry.name : `${relPath}/${entry.name}`;
          childRelPaths.push(childRel);
          stack.push(full);
        } else if (entry.isFile()) {
          if (isAppleDoubleOrJunk(entry.name)) {
            appleDoubleCount += 1;
            if (entry.name.startsWith('._')) {
              appleDoubleFiles.push(entry.name);
            }
            continue;
          }
          if (AUDIO_EXTS.has(path.extname(entry.name).toLowerCase())) {
            directAudio.push(entry.name);
          }
        }
      }

      rawMap.set(relPath, {
        relPath,
        absPath: dir.replace(/\\/g, '/'),
        folderName: path.basename(dir),
        parentRelPath,
        directAudio,
        appleDoubleCount,
        appleDoubleFiles,
        childRelPaths,
      });
    }

    const bottomUp = Array.from(rawMap.keys()).sort((a, b) => {
      const da = a === '.' ? 0 : a.split('/').length;
      const db = b === '.' ? 0 : b.split('/').length;
      return db - da || a.localeCompare(b);
    });

    const roleMap = new Map<string, FolderRole>();
    const totalTracksMap = new Map<string, number>();
    const discCountMap = new Map<string, number>();

    for (const rel of bottomUp) {
      const info = rawMap.get(rel)!;
      const childRoles = info.childRelPaths
        .map((c) => roleMap.get(c))
        .filter((r): r is FolderRole => Boolean(r));

      let role: FolderRole;
      if (rel === '.') {
        role = 'ROOT_CONTAINER';
      } else if (extractDiscNumber(info.folderName) !== null) {
        role = 'DISC_SUBFOLDER';
      } else if (DUMP_CONTAINER_RE.test(info.folderName)) {
        role = 'DUMP_OR_SINGLES_CONTAINER';
      } else {
        const discChildren = childRoles.filter((r) => r === 'DISC_SUBFOLDER').length;
        if (discChildren >= 2 || BOX_SET_MARKER_RE.test(info.folderName)) {
          role = 'BOX_SET_ROOT';
        } else if (
          childRoles.some((r) => r === 'ALBUM_ROOT' || r === 'BOX_SET_ROOT') &&
          info.directAudio.length < 5
        ) {
          role = 'ARTIST_CONTAINER';
        } else if (info.directAudio.length > 0 || discChildren === 1) {
          role = 'ALBUM_ROOT';
        } else if (childRoles.length > 0) {
          role = 'ARTIST_CONTAINER';
        } else {
          role = 'ALBUM_ROOT';
        }
      }

      roleMap.set(rel, role);
      discCountMap.set(
        rel,
        childRoles.filter((r) => r === 'DISC_SUBFOLDER').length,
      );
      totalTracksMap.set(
        rel,
        info.directAudio.length +
          info.childRelPaths.reduce((sum, c) => sum + (totalTracksMap.get(c) || 0), 0),
      );
    }

    const topDown = [...bottomUp].reverse();
    const clusterMap = new Map<string, string | null>();
    const metaMap = new Map<
      string,
      {
        artist: string | null;
        album: string | null;
        year: number | null;
        catalog_id: string | null;
        disc_no: number | null;
      }
    >();

    const records: MusicFolderRecord[] = [];
    const previewTracks: MusicPreviewTrack[] = [];
    let nextTrackId = 1;
    const roleCounts: Record<string, number> = {};
    let totalTracks = 0;
    let totalAppleDouble = 0;

    topDown.forEach((rel, idx) => {
      const info = rawMap.get(rel)!;
      const role = roleMap.get(rel)!;
      const parentRole = info.parentRelPath ? roleMap.get(info.parentRelPath) ?? null : null;
      const parentMeta = info.parentRelPath ? metaMap.get(info.parentRelPath) ?? null : null;

      let clusterRoot: string | null = null;
      if (role === 'ALBUM_ROOT' || role === 'BOX_SET_ROOT') {
        clusterRoot = rel;
      } else if (role === 'DISC_SUBFOLDER' && info.parentRelPath) {
        clusterRoot = clusterMap.get(info.parentRelPath) ?? info.parentRelPath;
      }
      clusterMap.set(rel, clusterRoot);

      const meta = parseFolderMeta(rel, role, parentRole, parentMeta);
      metaMap.set(rel, meta);

      roleCounts[role] = (roleCounts[role] || 0) + 1;
      totalTracks += info.directAudio.length;
      totalAppleDouble += info.appleDoubleCount;

      const isCluster = role === 'ALBUM_ROOT' || role === 'BOX_SET_ROOT' || role === 'DISC_SUBFOLDER';
      const totalClusterTracks = totalTracksMap.get(rel) || 0;
      const folderId = idx + 1;

      records.push({
        id: folderId,
        rel_path: rel,
        abs_path: info.absPath,
        folder_name: info.folderName,
        parent_rel_path: info.parentRelPath,
        cluster_root_rel_path: clusterRoot,
        role,
        parsed_artist: meta.artist,
        parsed_album: meta.album,
        parsed_year: meta.year,
        catalog_id: meta.catalog_id,
        disc_no: meta.disc_no,
        direct_track_count: info.directAudio.length,
        total_track_count: totalClusterTracks,
        disc_count: discCountMap.get(rel) || 0,
        appledouble_count: info.appleDoubleCount,
        appledouble_files: info.appleDoubleFiles,
        cohesion_status: !isCluster
          ? 'non_cohesive_container'
          : totalClusterTracks === 0
            ? 'empty'
            : 'cohesive',
        cohesion_notes: [],
        scanned_at: scannedAt,
      });

      for (const fname of info.directAudio) {
        previewTracks.push({
          id: nextTrackId++,
          folder_id: folderId,
          folder_rel_path: rel,
          cluster_root_rel_path: clusterRoot,
          path: `${info.absPath}/${fname}`,
          filename: fname,
          artist: meta.artist,
          album_artist: meta.artist,
          album: meta.album,
          title: path.basename(fname, path.extname(fname)),
          track_no: null,
          disc_no: meta.disc_no,
          year: meta.year,
        });
      }
    });

    cachedFolders = records;
    cachedTracks = previewTracks;
    cachedRoleCounts = roleCounts;

    res.json({
      status: 'completed',
      music_root: rootResolved.replace(/\\/g, '/'),
      root_exists: true,
      folders_scanned: records.length,
      tracks_indexed: totalTracks,
      appledouble_ignored: totalAppleDouble,
      role_counts: roleCounts,
      scanned_at: scannedAt,
    });
  });

  app.get('/api/music/folders', (req: Request, res: Response) => {
    const rawRole = typeof req.query.role === 'string' ? req.query.role.trim().toUpperCase() : '';
    const q = typeof req.query.q === 'string' ? req.query.q.slice(0, 200) : '';
    const qNorm = q.trim().toLowerCase();

    let items = cachedFolders;
    if (rawRole && rawRole !== 'ALL') {
      items = items.filter((f) => f.role === rawRole);
    }
    if (qNorm) {
      items = items.filter((f) =>
        [f.rel_path, f.folder_name, f.parsed_artist, f.parsed_album, f.catalog_id]
          .filter(Boolean)
          .join(' ')
          .toLowerCase()
          .includes(qNorm),
      );
    }

    res.json({
      items,
      total: items.length,
      role_filter: rawRole || 'ALL',
      query: q,
      role_counts: cachedRoleCounts,
    });
  });

  return {
    getFolders: () => cachedFolders,
    getTracks: () => cachedTracks,
  };
}
