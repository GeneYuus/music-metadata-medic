import crypto from 'node:crypto';
import type {Express, Request, Response} from 'express';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import type {Pass4VideoStore} from './server-mm-pass4';

const VIDEO_EXTS = new Set(['.mkv', '.mp4', '.mov', '.avi', '.ts', '.m4v']);
const AUDIO_EXTS = new Set(['.flac', '.mp3', '.m4a', '.dsf', '.wav', '.ogg', '.opus']);
const MAX_UPLOAD_BYTES = 512 * 1024 * 1024; // 512 MB safety cap in preview sandbox

interface AudioTags {
  artist: string;
  album_artist: string;
  album: string;
  title: string;
  year: number | null;
  disc_no: number | null;
  disc_total: number | null;
  track_no: number | null;
  track_total: number | null;
}

interface AudioAnomaly {
  code: string;
  severity: 'HIGH' | 'MEDIUM' | 'LOW';
  summary: string;
}

interface PreviewIntakeItem {
  intake_id: string;
  kind: 'video' | 'audio';
  source: 'intake' | 'path';
  filename: string;
  source_path: string;
  output_path: string;
  size_bytes: number;
  extension: string;
  format_detected: string | null;
  video_file_id: number | null;
  status: 'inspected' | 'fixed' | 'committed';
  tags: AudioTags;
  anomalies: AudioAnomaly[];
  committed_library: string | null;
  committed_path: string | null;
  created_at: string;
  updated_at: string;
}

function getPreviewStagingRoot(): string {
  const configured = process.env.STAGING_ROOT;
  if (configured && fs.existsSync(configured)) {
    try {
      fs.accessSync(configured, fs.constants.W_OK);
      return path.resolve(configured);
    } catch {
      // fall through to writable temp staging root in preview sandbox
    }
  }
  const fallback = path.join(os.tmpdir(), 'mm-staging');
  fs.mkdirSync(fallback, {recursive: true});
  return path.resolve(fallback);
}

function getPreviewLibraryRoots(): Record<'movies' | 'tv' | 'music' | 'staging', string> {
  const staging = getPreviewStagingRoot();
  const resolveOrFallback = (envVal: string | undefined, fallbackName: string): string => {
    if (envVal && fs.existsSync(envVal)) return path.resolve(envVal);
    const p = path.join(staging, 'libraries', fallbackName);
    fs.mkdirSync(p, {recursive: true});
    return path.resolve(p);
  };
  return {
    movies: resolveOrFallback(process.env.MOVIES_ROOT, 'movies'),
    tv: resolveOrFallback(process.env.TV_ROOT, 'tv'),
    music: resolveOrFallback(process.env.MUSIC_ROOT, 'music'),
    staging,
  };
}

function sanitizeFilename(raw: string): string {
  const base = path.basename(raw || 'media_upload');
  const cleaned = base.replace(/[^A-Za-z0-9._()\-\s]+/g, '_').replace(/^[.\s]+|[.\s]+$/g, '');
  return (cleaned || 'media_upload').slice(0, 180);
}

function resolveRealOrLexical(targetPath: string): string {
  const resolved = path.resolve(targetPath);
  try {
    return fs.realpathSync(resolved);
  } catch {
    return resolved;
  }
}

function isInsideDir(candidate: string, baseDir: string): boolean {
  const resolvedCandidate = resolveRealOrLexical(candidate);
  const resolvedBase = resolveRealOrLexical(baseDir);
  return (
    resolvedCandidate === resolvedBase ||
    resolvedCandidate.startsWith(`${resolvedBase}${path.sep}`)
  );
}

function detectMagicFormat(filePath: string): string | null {
  try {
    const fd = fs.openSync(filePath, 'r');
    const buf = Buffer.alloc(16);
    const bytesRead = fs.readSync(fd, buf, 0, 16, 0);
    fs.closeSync(fd);
    if (bytesRead < 4) return null;
    if (buf.subarray(0, 4).toString('ascii') === 'fLaC') return 'flac';
    if (buf.subarray(0, 3).toString('ascii') === 'ID3') return 'mp3';
    if (buf[0] === 0xff && (buf[1] & 0xe0) === 0xe0) return 'mp3';
    if (buf.subarray(4, 8).toString('ascii') === 'ftyp') return 'm4a';
    if (buf.subarray(0, 4).toString('ascii') === 'OggS') return 'ogg';
    if (buf.subarray(0, 4).toString('ascii') === 'RIFF') return 'wav';
    if (buf.subarray(0, 4).toString('ascii') === 'DSD ') return 'dsf';
    if (buf[0] === 0x1a && buf[1] === 0x45 && buf[2] === 0xdf && buf[3] === 0xa3) return 'mkv';
    return null;
  } catch {
    return null;
  }
}

function inferAudioTags(filename: string, ext: string, detected: string | null): {
  tags: AudioTags;
  anomalies: AudioAnomaly[];
  format_detected: string;
  format_mismatch: boolean;
} {
  const stem = path.parse(filename).name;
  const parts = stem.split(' - ').map((p) => p.trim()).filter(Boolean);
  let trackNo: number | null = null;
  let title = stem;
  let artist = '';
  let album = '';

  const trackMatch = stem.match(/^(\d{1,2})[\s._-]+(.+)$/);
  if (trackMatch) {
    trackNo = Number(trackMatch[1]);
    title = trackMatch[2].trim();
  }
  if (parts.length >= 3) {
    artist = parts[0];
    album = parts[1];
    title = parts.slice(2).join(' - ');
  } else if (parts.length === 2) {
    artist = parts[0];
    title = parts[1];
  }

  const tags: AudioTags = {
    artist,
    album_artist: artist,
    album,
    title,
    year: null,
    disc_no: 1,
    disc_total: 1,
    track_no: trackNo,
    track_total: null,
  };

  const extClean = ext.replace('.', '').toLowerCase();
  const formatMismatch = Boolean(detected && detected !== extClean && !(extClean === 'opus' && detected === 'ogg'));
  const anomalies: AudioAnomaly[] = [];
  if (formatMismatch) {
    anomalies.push({
      code: 'FORMAT_MISMATCH',
      severity: 'HIGH',
      summary: `Container header (${detected}) does not match ${ext} extension.`,
    });
  }
  if (!tags.album_artist) {
    anomalies.push({
      code: 'SINGLE_ARTIST_AA_MISMATCH',
      severity: 'MEDIUM',
      summary: 'Album Artist is empty; populate to keep albums grouped in Jellyfin & Control4.',
    });
  }
  return {
    tags,
    anomalies,
    format_detected: detected || extClean,
    format_mismatch: formatMismatch,
  };
}

function recomputeAudioAnomalies(tags: AudioTags, ext: string, detected: string | null): AudioAnomaly[] {
  const extClean = ext.replace('.', '').toLowerCase();
  const anomalies: AudioAnomaly[] = [];
  if (detected && detected !== extClean && !(extClean === 'opus' && detected === 'ogg')) {
    anomalies.push({
      code: 'FORMAT_MISMATCH',
      severity: 'HIGH',
      summary: `Container header (${detected}) does not match ${ext} extension.`,
    });
  }
  if (!tags.album_artist.trim()) {
    anomalies.push({
      code: 'SINGLE_ARTIST_AA_MISMATCH',
      severity: 'MEDIUM',
      summary: 'Album Artist is empty; populate to keep albums grouped in Jellyfin & Control4.',
    });
  } else if (/(?:\b[A-Z]{2,6}[-_]?\d{3,6}\b|\b(?:19|20)\d{2}\b)/.test(tags.album_artist)) {
    anomalies.push({
      code: 'CATALOG_OR_DATE_IN_AA',
      severity: 'MEDIUM',
      summary: 'Catalog number or release date detected inside Album Artist.',
    });
  }
  return anomalies;
}

/**
 * Parse multipart/form-data stream in bounded chunks and write the uploaded file
 * directly to disk under staging/intake/<id>/<filename>.
 */
async function streamMultipartFileToDisk(
  req: Request,
  stagingRoot: string,
): Promise<{intakeId: string; filename: string; destPath: string; sizeBytes: number}> {
  const contentType = String(req.headers['content-type'] || '');
  const boundaryMatch = contentType.match(/boundary=(?:"([^"]+)"|([^;]+))/i);
  if (!boundaryMatch) {
    throw new Error('Missing multipart/form-data boundary');
  }
  const boundary = boundaryMatch[1] || boundaryMatch[2];
  const boundaryMarker = Buffer.from(`\r\n--${boundary}`);
  const initialBoundary = Buffer.from(`--${boundary}`);

  const intakeId = crypto.randomBytes(6).toString('hex');
  const intakeDir = path.join(stagingRoot, 'intake', intakeId);
  fs.mkdirSync(intakeDir, {recursive: true});

  return new Promise((resolve, reject) => {
    let headerBuffer = Buffer.alloc(0);
    let headersParsed = false;
    let filename = 'media_upload';
    let destPath = '';
    let writeStream: fs.WriteStream | null = null;
    let pendingTail = Buffer.alloc(0);
    let totalBytes = 0;
    let finishedFile = false;
    let failed = false;

    const fail = (err: Error) => {
      if (failed) return;
      failed = true;
      if (writeStream) writeStream.destroy();
      try {
        fs.rmSync(intakeDir, {recursive: true, force: true});
      } catch {
        // ignore cleanup error
      }
      reject(err);
    };

    const writeChunk = (buf: Buffer) => {
      if (!writeStream || buf.length === 0) return;
      totalBytes += buf.length;
      if (totalBytes > MAX_UPLOAD_BYTES) {
        fail(new Error('Upload exceeds preview sandbox 512 MB limit'));
        return;
      }
      writeStream.write(buf);
    };

    req.on('data', (chunk: Buffer) => {
      if (failed || finishedFile) return;

      if (!headersParsed) {
        headerBuffer = Buffer.concat([headerBuffer, chunk]);
        const headerEnd = headerBuffer.indexOf(Buffer.from('\r\n\r\n'));
        if (headerEnd === -1) {
          if (headerBuffer.length > 65536) {
            fail(new Error('Malformed multipart headers'));
          }
          return;
        }
        const headerText = headerBuffer.subarray(0, headerEnd).toString('utf8');
        if (!headerText.includes(initialBoundary.toString('utf8'))) {
          fail(new Error('Invalid multipart stream boundary'));
          return;
        }
        const fnMatch = headerText.match(/filename="([^"]+)"/i);
        filename = sanitizeFilename(fnMatch?.[1] || 'media_upload');
        const uploadExt = path.extname(filename).toLowerCase();
        if (!VIDEO_EXTS.has(uploadExt) && !AUDIO_EXTS.has(uploadExt)) {
          fail(
            new Error(
              `Unsupported media extension '${uploadExt || '(none)'}'. Supported video: .mkv, .mp4, .mov, .avi, .ts, .m4v. Supported audio: .flac, .mp3, .m4a, .dsf, .wav, .ogg, .opus.`,
            ),
          );
          return;
        }
        destPath = path.resolve(intakeDir, filename);
        if (!isInsideDir(destPath, intakeDir)) {
          fail(new Error('Invalid upload filename'));
          return;
        }
        writeStream = fs.createWriteStream(destPath);
        writeStream.on('error', fail);
        headersParsed = true;

        const bodyStart = headerBuffer.subarray(headerEnd + 4);
        headerBuffer = Buffer.alloc(0);
        pendingTail = bodyStart;
      } else {
        pendingTail = Buffer.concat([pendingTail, chunk]);
      }

      const endIdx = pendingTail.indexOf(boundaryMarker);
      if (endIdx !== -1) {
        writeChunk(pendingTail.subarray(0, endIdx));
        pendingTail = Buffer.alloc(0);
        finishedFile = true;
      } else if (pendingTail.length > boundaryMarker.length + 16) {
        const safeLen = pendingTail.length - (boundaryMarker.length + 16);
        writeChunk(pendingTail.subarray(0, safeLen));
        pendingTail = pendingTail.subarray(safeLen);
      }
    });

    req.on('end', () => {
      if (failed) return;
      if (!headersParsed || !writeStream) {
        fail(new Error('No file field found in multipart upload'));
        return;
      }
      if (!finishedFile && pendingTail.length > 0) {
        const endIdx = pendingTail.indexOf(boundaryMarker);
        writeChunk(endIdx !== -1 ? pendingTail.subarray(0, endIdx) : pendingTail);
      }
      writeStream.end(() => {
        if (!failed) {
          resolve({intakeId, filename, destPath, sizeBytes: totalBytes});
        }
      });
    });

    req.on('error', (err) => fail(err));
  });
}

export function registerMmPass6Routes(app: Express, pass4Store: Pass4VideoStore): void {
  const intakeStore = new Map<string, PreviewIntakeItem>();
  const runtimeSettings = {
    arr_auto_remux_on_import: (process.env.ARR_AUTO_REMUX_ON_IMPORT || 'false').toLowerCase() === 'true',
    keep_lossless_audio_default: (process.env.KEEP_LOSSLESS_AUDIO_DEFAULT || 'false').toLowerCase() === 'true',
    foreign_default_audio:
      process.env.FOREIGN_DEFAULT_AUDIO === 'english' ? 'english' : 'original',
    always_use_staging: (process.env.ALWAYS_USE_STAGING || 'true').toLowerCase() !== 'false',
    external_enrichment_default:
      (process.env.EXTERNAL_ENRICHMENT_DEFAULT || 'false').toLowerCase() === 'true',
    relocate_files_default: (process.env.RELOCATE_FILES_DEFAULT || 'false').toLowerCase() === 'true',
    min_free_space_multiplier: Number(process.env.MIN_FREE_SPACE_MULTIPLIER || 1.15),
    staging_space_multiplier: Number(process.env.STAGING_SPACE_MULTIPLIER || 2.1),
    video_max_concurrency: Number(process.env.VIDEO_MAX_CONCURRENCY || 1),
    video_transcode_hw_accel: process.env.VIDEO_TRANSCODE_HW_ACCEL || 'cpu',
  };

  app.get('/api/intake', (req: Request, res: Response) => {
    const limit = Math.min(Math.max(Number(req.query.limit || 50), 1), 200);
    const items = Array.from(intakeStore.values())
      .sort((a, b) => b.created_at.localeCompare(a.created_at))
      .slice(0, limit);
    res.json({items, total: items.length});
  });

  app.post('/api/intake/upload', async (req: Request, res: Response) => {
    const stagingRoot = getPreviewStagingRoot();
    try {
      const uploaded = await streamMultipartFileToDisk(req, stagingRoot);
      const ext = path.extname(uploaded.filename).toLowerCase();
      const now = new Date().toISOString();

      if (VIDEO_EXTS.has(ext)) {
        const video = pass4Store.upsertVideo(uploaded.destPath, 'movie', {
          source: 'intake',
          title: path.parse(uploaded.filename).name.replace(/[._]+/g, ' ').trim(),
        });
        const plan = pass4Store.getPlan(video.id);
        const item: PreviewIntakeItem = {
          intake_id: uploaded.intakeId,
          kind: 'video',
          source: 'intake',
          filename: uploaded.filename,
          source_path: uploaded.destPath,
          output_path: uploaded.destPath,
          size_bytes: uploaded.sizeBytes,
          extension: ext,
          format_detected: video.container,
          video_file_id: video.id,
          status: 'inspected',
          tags: {
            artist: '',
            album_artist: '',
            album: '',
            title: video.title,
            year: video.year,
            disc_no: null,
            disc_total: null,
            track_no: null,
            track_total: null,
          },
          anomalies: [],
          committed_library: null,
          committed_path: null,
          created_at: now,
          updated_at: now,
        };
        intakeStore.set(item.intake_id, item);
        res.json({intake: item, kind: 'video', video, plan: plan ? {video, ...plan} : null});
        return;
      }

      if (AUDIO_EXTS.has(ext)) {
        const detected = detectMagicFormat(uploaded.destPath);
        const audioInfo = inferAudioTags(uploaded.filename, ext, detected);
        const item: PreviewIntakeItem = {
          intake_id: uploaded.intakeId,
          kind: 'audio',
          source: 'intake',
          filename: uploaded.filename,
          source_path: uploaded.destPath,
          output_path: uploaded.destPath,
          size_bytes: uploaded.sizeBytes,
          extension: ext,
          format_detected: audioInfo.format_detected,
          video_file_id: null,
          status: 'inspected',
          tags: audioInfo.tags,
          anomalies: audioInfo.anomalies,
          committed_library: null,
          committed_path: null,
          created_at: now,
          updated_at: now,
        };
        intakeStore.set(item.intake_id, item);
        res.json({intake: item, kind: 'audio', audio: audioInfo});
        return;
      }

      fs.rmSync(path.dirname(uploaded.destPath), {recursive: true, force: true});
      res.status(400).json({
        detail: `Unsupported media extension '${ext || '(none)'}'. Supported video: .mkv, .mp4, .mov, .avi, .ts, .m4v. Supported audio: .flac, .mp3, .m4a, .dsf, .wav, .ogg, .opus.`,
      });
    } catch (err) {
      res.status(400).json({
        detail: err instanceof Error ? err.message : 'Upload failed',
      });
    }
  });

  app.post('/api/intake/path', (req: Request, res: Response) => {
    const rawPath = String((req.body as {path?: string})?.path || '').trim();
    if (!rawPath) {
      res.status(400).json({detail: 'Server path is required'});
      return;
    }
    const roots = getPreviewLibraryRoots();
    const resolved = path.resolve(rawPath);
    const matchedRoot = (Object.entries(roots) as Array<[keyof typeof roots, string]>).find(([, dir]) =>
      isInsideDir(resolved, dir),
    );
    if (!matchedRoot) {
      res.status(403).json({
        detail:
          'Path must reside within configured /media/music, /media/movies, /media/tv, or /staging roots',
      });
      return;
    }
    if (!fs.existsSync(resolved) || !fs.statSync(resolved).isFile()) {
      res.status(404).json({detail: `File not found: ${resolved}`});
      return;
    }

    const ext = path.extname(resolved).toLowerCase();
    const filename = path.basename(resolved);
    const sizeBytes = fs.statSync(resolved).size;
    const intakeId = `path_${crypto.randomBytes(5).toString('hex')}`;
    const now = new Date().toISOString();

    if (VIDEO_EXTS.has(ext)) {
      const libType = matchedRoot[0] === 'tv' ? 'tv' : 'movie';
      const video = pass4Store.upsertVideo(resolved, libType, {source: 'library'});
      const plan = pass4Store.getPlan(video.id);
      const item: PreviewIntakeItem = {
        intake_id: intakeId,
        kind: 'video',
        source: 'path',
        filename,
        source_path: resolved,
        output_path: resolved,
        size_bytes: sizeBytes,
        extension: ext,
        format_detected: video.container,
        video_file_id: video.id,
        status: 'inspected',
        tags: {
          artist: '',
          album_artist: '',
          album: '',
          title: video.title,
          year: video.year,
          disc_no: null,
          disc_total: null,
          track_no: null,
          track_total: null,
        },
        anomalies: [],
        committed_library: null,
        committed_path: null,
        created_at: now,
        updated_at: now,
      };
      intakeStore.set(intakeId, item);
      res.json({intake: item, kind: 'video', video, plan: plan ? {video, ...plan} : null});
      return;
    }

    if (AUDIO_EXTS.has(ext)) {
      const detected = detectMagicFormat(resolved);
      const audioInfo = inferAudioTags(filename, ext, detected);
      const item: PreviewIntakeItem = {
        intake_id: intakeId,
        kind: 'audio',
        source: 'path',
        filename,
        source_path: resolved,
        output_path: resolved,
        size_bytes: sizeBytes,
        extension: ext,
        format_detected: audioInfo.format_detected,
        video_file_id: null,
        status: 'inspected',
        tags: audioInfo.tags,
        anomalies: audioInfo.anomalies,
        committed_library: null,
        committed_path: null,
        created_at: now,
        updated_at: now,
      };
      intakeStore.set(intakeId, item);
      res.json({intake: item, kind: 'audio', audio: audioInfo});
      return;
    }

    res.status(400).json({detail: `Unsupported media extension '${ext || '(none)'}'`});
  });

  app.post('/api/intake/:intakeId/audio/apply', (req: Request, res: Response) => {
    const item = intakeStore.get(String(req.params.intakeId));
    if (!item) {
      res.status(404).json({detail: 'Intake item not found'});
      return;
    }
    if (item.kind !== 'audio') {
      res.status(400).json({detail: 'Intake item is not an audio file'});
      return;
    }
    const body = (req.body || {}) as Partial<AudioTags> & {
      id3v23?: boolean;
      strip_mb_ids?: boolean;
    };
    item.tags = {
      artist: typeof body.artist === 'string' ? body.artist : item.tags.artist,
      album_artist:
        typeof body.album_artist === 'string' ? body.album_artist : item.tags.album_artist,
      album: typeof body.album === 'string' ? body.album : item.tags.album,
      title: typeof body.title === 'string' ? body.title : item.tags.title,
      year: body.year !== undefined ? (body.year === null ? null : Number(body.year)) : item.tags.year,
      disc_no:
        body.disc_no !== undefined
          ? body.disc_no === null
            ? null
            : Number(body.disc_no)
          : item.tags.disc_no,
      disc_total:
        body.disc_total !== undefined
          ? body.disc_total === null
            ? null
            : Number(body.disc_total)
          : item.tags.disc_total,
      track_no:
        body.track_no !== undefined
          ? body.track_no === null
            ? null
            : Number(body.track_no)
          : item.tags.track_no,
      track_total:
        body.track_total !== undefined
          ? body.track_total === null
            ? null
            : Number(body.track_total)
          : item.tags.track_total,
    };
    const detected = detectMagicFormat(item.output_path);
    item.anomalies = recomputeAudioAnomalies(item.tags, item.extension, detected);
    item.status = 'fixed';
    item.updated_at = new Date().toISOString();

    res.json({
      intake: item,
      write_result: {
        ok: true,
        status: 'ok',
        id3_version: body.id3v23 !== false ? 'ID3v2.3' : 'ID3v2.4',
        stripped_mb_ids: body.strip_mb_ids !== false ? {musicbrainz: ['cleared']} : {},
      },
      audio: {
        format_detected: item.format_detected || item.extension.replace('.', ''),
        format_mismatch: item.anomalies.some((a) => a.code === 'FORMAT_MISMATCH'),
        tags: item.tags,
        anomalies: item.anomalies,
        has_mb_ids: false,
      },
    });
  });

  app.get('/api/intake/:intakeId/download', (req: Request, res: Response) => {
    const item = intakeStore.get(String(req.params.intakeId));
    if (!item) {
      res.status(404).json({detail: 'Intake item not found'});
      return;
    }
    const roots = getPreviewLibraryRoots();
    const target = path.resolve(item.output_path);
    const allowed = Object.values(roots).some((dir) => isInsideDir(target, dir));
    if (!allowed || !fs.existsSync(target)) {
      res.status(404).json({detail: 'Output file is not available for download'});
      return;
    }
    res.download(target, path.basename(target));
  });

  app.post('/api/intake/:intakeId/commit', (req: Request, res: Response) => {
    const item = intakeStore.get(String(req.params.intakeId));
    if (!item) {
      res.status(404).json({detail: 'Intake item not found'});
      return;
    }
    const body = (req.body || {}) as {
      library?: 'movies' | 'tv' | 'music';
      subfolder?: string;
      filename?: string;
    };
    const library = body.library;
    if (library !== 'movies' && library !== 'tv' && library !== 'music') {
      res.status(400).json({detail: 'library must be movies, tv, or music'});
      return;
    }
    const roots = getPreviewLibraryRoots();
    const intakeBase = path.join(roots.staging, 'intake');
    const srcPath = path.resolve(item.output_path);
    if (!isInsideDir(srcPath, intakeBase) || !fs.existsSync(srcPath)) {
      res.status(403).json({detail: 'Only staged intake files can be committed'});
      return;
    }

    const safeSub = String(body.subfolder || '')
      .replace(/\\/g, '/')
      .split('/')
      .map((seg) => seg.replace(/[^A-Za-z0-9._()\-\s]+/g, '_').trim())
      .filter((seg) => seg && seg !== '.' && seg !== '..');

    const destRoot = roots[library];
    const destDir = path.resolve(destRoot, ...safeSub);
    if (!isInsideDir(destDir, destRoot)) {
      res.status(403).json({detail: 'Destination escapes library root'});
      return;
    }
    fs.mkdirSync(destDir, {recursive: true});

    let targetName = sanitizeFilename(body.filename || item.filename);
    const srcExt = path.extname(srcPath);
    if (path.extname(targetName).toLowerCase() !== srcExt.toLowerCase()) {
      targetName = `${path.parse(targetName).name}${srcExt}`;
    }
    let destPath = path.resolve(destDir, targetName);
    if (!isInsideDir(destPath, destRoot)) {
      res.status(403).json({detail: 'Destination filename escapes library root'});
      return;
    }
    if (fs.existsSync(destPath)) {
      const parsed = path.parse(destPath);
      destPath = path.resolve(destDir, `${parsed.name}_${item.intake_id.slice(0, 6)}${parsed.ext}`);
    }
    fs.copyFileSync(srcPath, destPath);
    try {
      fs.unlinkSync(srcPath);
    } catch {
      // ignore if locked
    }

    item.status = 'committed';
    item.output_path = destPath;
    item.committed_library = library;
    item.committed_path = destPath;
    item.updated_at = new Date().toISOString();

    res.json({
      intake: item,
      committed_path: destPath,
      library,
      notifications: {
        jellyfin: {triggered: true, scope: library === 'music' ? 'music' : 'video'},
        arr: library === 'music' ? null : {status: 'completed'},
      },
    });
  });

  app.get('/api/settings/runtime', (_req: Request, res: Response) => {
    res.json(runtimeSettings);
  });

  app.patch('/api/settings/runtime', (req: Request, res: Response) => {
    const body = (req.body || {}) as Record<string, unknown>;
    if (typeof body.arr_auto_remux_on_import === 'boolean') {
      runtimeSettings.arr_auto_remux_on_import = body.arr_auto_remux_on_import;
      process.env.ARR_AUTO_REMUX_ON_IMPORT = String(body.arr_auto_remux_on_import);
    }
    if (typeof body.keep_lossless_audio_default === 'boolean') {
      runtimeSettings.keep_lossless_audio_default = body.keep_lossless_audio_default;
      process.env.KEEP_LOSSLESS_AUDIO_DEFAULT = String(body.keep_lossless_audio_default);
    }
    if (body.foreign_default_audio === 'original' || body.foreign_default_audio === 'english') {
      runtimeSettings.foreign_default_audio = body.foreign_default_audio;
      process.env.FOREIGN_DEFAULT_AUDIO = body.foreign_default_audio;
    }
    if (typeof body.always_use_staging === 'boolean') {
      runtimeSettings.always_use_staging = body.always_use_staging;
      process.env.ALWAYS_USE_STAGING = String(body.always_use_staging);
    }
    if (typeof body.external_enrichment_default === 'boolean') {
      runtimeSettings.external_enrichment_default = body.external_enrichment_default;
      process.env.EXTERNAL_ENRICHMENT_DEFAULT = String(body.external_enrichment_default);
    }
    if (typeof body.relocate_files_default === 'boolean') {
      runtimeSettings.relocate_files_default = body.relocate_files_default;
      process.env.RELOCATE_FILES_DEFAULT = String(body.relocate_files_default);
    }
    if (
      body.video_transcode_hw_accel === 'cpu' ||
      body.video_transcode_hw_accel === 'nvenc' ||
      body.video_transcode_hw_accel === 'qsv'
    ) {
      runtimeSettings.video_transcode_hw_accel = body.video_transcode_hw_accel;
      process.env.VIDEO_TRANSCODE_HW_ACCEL = body.video_transcode_hw_accel;
    }
    res.json(runtimeSettings);
  });
}
