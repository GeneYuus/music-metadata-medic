import crypto from 'node:crypto';
import type {Express, Request, Response} from 'express';
import path from 'node:path';
import type {MmPass1State, MusicFolderRecord, MusicPreviewTrack} from './server-mm-pass1';

export type DetectorCode =
  | 'SINGLE_ARTIST_AA_MISMATCH'
  | 'SPLIT_SINGLE_MISATTRIBUTION'
  | 'CATALOG_OR_DATE_IN_AA'
  | 'MULTI_ARTIST_NON_VA_SPLIT'
  | 'SHATTERED_BOX_SET'
  | 'CROSS_FOLDER_ALBUM_SPLIT'
  | 'APPLEDOUBLE_OR_CORRUPT'
  | 'FOLDER_VS_TAG_DRIFT';

export type AuditSeverity = 'HIGH' | 'MEDIUM' | 'LOW';
export type AuditStatus = 'open' | 'dismissed' | 'resolved';
export type DiscResolutionMode = 'TAG_ONLY' | 'MATERIALIZE_DISCS';

const ALL_DETECTOR_CODES: readonly DetectorCode[] = [
  'SINGLE_ARTIST_AA_MISMATCH',
  'SPLIT_SINGLE_MISATTRIBUTION',
  'CATALOG_OR_DATE_IN_AA',
  'MULTI_ARTIST_NON_VA_SPLIT',
  'SHATTERED_BOX_SET',
  'CROSS_FOLDER_ALBUM_SPLIT',
  'APPLEDOUBLE_OR_CORRUPT',
  'FOLDER_VS_TAG_DRIFT',
];

const ALL_SEVERITIES: readonly AuditSeverity[] = ['HIGH', 'MEDIUM', 'LOW'];
const VA_ALIASES = new Set(['various artists', 'various', 'va', 'v a', 'compilation', 'compilations']);
const FLAT_DISC_TRACK_RE = /^\s*(\d{1,2})\s*-\s*(\d{1,3})(?=\D|$)/;
const LEADING_TRACK_RE = /^\s*(\d{1,3})(?=[\s.\-_]|$)/;
const DISC_SUBFOLDER_RE = /^(?:Disc|CD|Disk|Volume|Vol\.?|Plate|Side)\s*(\d+|[A-Z])(?:\b|[\s\-_.:])/i;
const CATALOG_PAREN_RE = /^\(\s*[A-Z]{2,8}\s*\d+[A-Z0-9]*\s*\)/i;
const CATALOG_BRACKET_RE = /^\[\s*[A-Z]{2,8}\s*\d+[A-Z0-9]*\s*\]/i;
const DATE_PREFIX_RE = /^\d{4}[.\-]\d{2}/;

interface StoredFinding {
  id: number;
  fingerprint: string;
  folder_id: number | null;
  track_id: number | null;
  folder_rel_path: string | null;
  detector_code: DetectorCode;
  severity: AuditSeverity;
  status: AuditStatus;
  summary: string;
  details: Record<string, unknown>;
  proposed_diff: Record<string, unknown>;
  created_at: string;
  resolved_at: string | null;
  dismissed_reason: string | null;
  dismissed_at: string | null;
}

function normalizeAlnum(raw: string | null | undefined): string {
  if (!raw) return '';
  return raw
    .replace(/[\u2018\u2019]/g, "'")
    .replace(/[\u201c\u201d]/g, '"')
    .replace(/[\u2013\u2014\u2212]/g, '-')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '');
}

function isVariousArtists(raw: string | null | undefined): boolean {
  if (!raw) return false;
  const cleaned = raw.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  return VA_ALIASES.has(cleaned);
}

function normalizeDisplayArtist(raw: string): string {
  const cleaned = raw.replace(/\s+/g, ' ').trim();
  const alpha = cleaned.replace(/[^A-Za-z]/g, '');
  if (!alpha || alpha !== alpha.toUpperCase() || alpha.length <= 3) return cleaned;
  return cleaned
    .split(' ')
    .map((tok) => {
      const a = tok.replace(/[^A-Za-z]/g, '');
      if (a.length <= 2 || ['DJ', 'MC', 'PFM', 'LTJ', 'MF', 'DB'].includes(a)) return tok.toUpperCase();
      return tok.charAt(0).toUpperCase() + tok.slice(1).toLowerCase();
    })
    .join(' ');
}

function fingerprintFor(code: DetectorCode, scope: string): string {
  return crypto
    .createHash('sha256')
    .update(`${code}|${scope.trim().toLowerCase()}`)
    .digest('hex')
    .slice(0, 24);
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

function inferDiscTrack(filename: string): {discNo: number | null; trackNo: number | null} {
  const fm = FLAT_DISC_TRACK_RE.exec(filename);
  if (fm) {
    const d = Number(fm[1]);
    const t = Number(fm[2]);
    return {discNo: d > 0 ? d : null, trackNo: t > 0 ? t : null};
  }
  const tm = LEADING_TRACK_RE.exec(filename);
  if (tm) {
    const t = Number(tm[1]);
    return {discNo: null, trackNo: t > 0 ? t : null};
  }
  return {discNo: null, trackNo: null};
}

function isCatalogOrDateInAa(aa: string | null | undefined): boolean {
  if (!aa || !aa.trim()) return false;
  const s = aa.trim();
  return (
    CATALOG_PAREN_RE.test(s) ||
    CATALOG_BRACKET_RE.test(s) ||
    DATE_PREFIX_RE.test(s) ||
    s.includes('\u2013') ||
    s.includes('\u2014') ||
    s.includes(' - ')
  );
}

export function registerMmPass2Routes(app: Express, pass1State: MmPass1State): void {
  let nextFindingId = 1;
  const findingsByFingerprint = new Map<string, StoredFinding>();

  function buildFindings(folders: MusicFolderRecord[], tracks: MusicPreviewTrack[]) {
    const foldersByRel = new Map<string, MusicFolderRecord>();
    for (const f of folders) foldersByRel.set(f.rel_path, f);

    const tracksByScope = new Map<string, MusicPreviewTrack[]>();
    for (const t of tracks) {
      if (t.filename.startsWith('._')) continue;
      const scope = t.cluster_root_rel_path || t.folder_rel_path;
      const list = tracksByScope.get(scope) ?? [];
      list.push(t);
      tracksByScope.set(scope, list);
    }

    const detected: Array<Omit<StoredFinding, 'id' | 'status' | 'created_at' | 'resolved_at' | 'dismissed_reason' | 'dismissed_at'>> = [];
    const seen = new Set<string>();

    const push = (item: Omit<StoredFinding, 'id' | 'status' | 'created_at' | 'resolved_at' | 'dismissed_reason' | 'dismissed_at'>) => {
      if (!seen.has(item.fingerprint)) {
        seen.add(item.fingerprint);
        detected.push(item);
      }
    };

    for (const folder of folders) {
      for (const adFile of folder.appledouble_files ?? []) {
        if (!adFile.startsWith('._')) continue;
        const fullRel = folder.rel_path === '.' ? adFile : `${folder.rel_path}/${adFile}`;
        push({
          fingerprint: fingerprintFor('APPLEDOUBLE_OR_CORRUPT', fullRel),
          folder_id: folder.id,
          track_id: null,
          folder_rel_path: folder.rel_path,
          detector_code: 'APPLEDOUBLE_OR_CORRUPT',
          severity: 'LOW',
          summary: `macOS AppleDouble resource fork '${adFile}' in '${folder.rel_path}'`,
          details: {kind: 'appledouble', filename: adFile, rel_path: fullRel, folder_rel_path: folder.rel_path},
          proposed_diff: {action: 'safe_cleanup_confirmation', auto_delete: false, target_path: `${folder.abs_path}/${adFile}`},
        });
      }
    }

    for (const [scopeRel, scopeTracks] of tracksByScope.entries()) {
      const folder = foldersByRel.get(scopeRel);
      if (!folder || folder.role === 'DUMP_OR_SINGLES_CONTAINER') continue;

      const artistMap = new Map<string, string>();
      const aaSet = new Set<string>();
      let missingAa = 0;

      for (const t of scopeTracks) {
        if (t.artist && t.artist.trim()) {
          const k = normalizeAlnum(t.artist);
          if (k && !artistMap.has(k)) artistMap.set(k, t.artist.trim());
        }
        if (t.album_artist && t.album_artist.trim()) {
          aaSet.add(t.album_artist.trim());
        } else {
          missingAa += 1;
        }
      }

      const distinctArtists = Array.from(artistMap.entries());
      const distinctAas = Array.from(aaSet).sort();

      const polluted = distinctAas.filter((aa) => isCatalogOrDateInAa(aa));
      if (polluted.length > 0) {
        const proposedAa =
          distinctArtists.length === 1
            ? normalizeDisplayArtist(distinctArtists[0][1])
            : distinctArtists.length >= 2
              ? 'Various Artists'
              : folder.parsed_artist || null;
        push({
          fingerprint: fingerprintFor('CATALOG_OR_DATE_IN_AA', scopeRel),
          folder_id: folder.id,
          track_id: null,
          folder_rel_path: scopeRel,
          detector_code: 'CATALOG_OR_DATE_IN_AA',
          severity: 'HIGH',
          summary: `Polluted album_artist '${polluted[0]}' in '${scopeRel}'`,
          details: {folder_rel_path: scopeRel, current_album_artists: distinctAas, track_count: scopeTracks.length},
          proposed_diff: {
            album_artist: {from: distinctAas, to: proposedAa},
            album: {from: scopeTracks[0]?.album ?? null, to: folder.parsed_album},
            strip_tags: ['MUSICBRAINZ_ALBUMID', 'MUSICBRAINZ_ALBUMARTISTID'],
          },
        });
      }

      if (distinctArtists.length === 1) {
        const [soleKey, soleRaw] = distinctArtists[0];
        const soleClean = normalizeDisplayArtist(soleRaw);
        const badAas = distinctAas.filter(
          (aa) => !isCatalogOrDateInAa(aa) && (isVariousArtists(aa) || normalizeAlnum(aa) !== soleKey),
        );
        if (missingAa > 0 || badAas.length > 0) {
          push({
            fingerprint: fingerprintFor('SINGLE_ARTIST_AA_MISMATCH', scopeRel),
            folder_id: folder.id,
            track_id: null,
            folder_rel_path: scopeRel,
            detector_code: 'SINGLE_ARTIST_AA_MISMATCH',
            severity: 'HIGH',
            summary: `Solo-artist folder '${scopeRel}' (${soleClean}) has mismatched album_artist '${badAas.join(', ') || '(missing)'}'`,
            details: {
              folder_rel_path: scopeRel,
              sole_artist: soleRaw,
              current_album_artists: distinctAas.length ? distinctAas : ['(missing)'],
              track_count: scopeTracks.length,
            },
            proposed_diff: {
              album_artist: {from: distinctAas.length ? distinctAas : ['(missing)'], to: soleClean},
              strip_tags: ['MUSICBRAINZ_ALBUMID', 'MUSICBRAINZ_ALBUMARTISTID'],
              attribution_policy: 'solo_artist',
            },
          });
        }
      } else if (distinctArtists.length >= 2) {
        const allVa = missingAa === 0 && distinctAas.length > 0 && distinctAas.every((aa) => isVariousArtists(aa));
        if (!allVa) {
          push({
            fingerprint: fingerprintFor('MULTI_ARTIST_NON_VA_SPLIT', scopeRel),
            folder_id: folder.id,
            track_id: null,
            folder_rel_path: scopeRel,
            detector_code: 'MULTI_ARTIST_NON_VA_SPLIT',
            severity: 'MEDIUM',
            summary: `Multi-artist split/compilation '${scopeRel}' (${distinctArtists.length} artists) is not tagged 'Various Artists'`,
            details: {
              folder_rel_path: scopeRel,
              distinct_artists: distinctArtists.map(([, v]) => v),
              current_album_artists: distinctAas.length ? distinctAas : ['(missing)'],
              track_count: scopeTracks.length,
            },
            proposed_diff: {
              album_artist: {from: distinctAas.length ? distinctAas : ['(missing)'], to: 'Various Artists'},
              preserve_track_artists: true,
              strip_tags: ['MUSICBRAINZ_ALBUMID', 'MUSICBRAINZ_ALBUMARTISTID'],
            },
          });
        }
      }
    }

    return detected;
  }

  app.post('/api/music/audit/run', (_req: Request, res: Response) => {
    const t0 = performance.now();
    const auditedAt = new Date().toISOString();
    const detected = buildFindings(pass1State.getFolders(), pass1State.getTracks());
    const detectedSet = new Set(detected.map((d) => d.fingerprint));

    // Remove stale open findings while preserving dismissed findings
    for (const [fp, existing] of findingsByFingerprint.entries()) {
      if (existing.status === 'open' && !detectedSet.has(fp)) {
        findingsByFingerprint.delete(fp);
      }
    }

    for (const item of detected) {
      const existing = findingsByFingerprint.get(item.fingerprint);
      if (existing) {
        existing.folder_id = item.folder_id;
        existing.track_id = item.track_id;
        existing.folder_rel_path = item.folder_rel_path;
        existing.summary = item.summary;
        existing.details = item.details;
        existing.proposed_diff = item.proposed_diff;
      } else {
        findingsByFingerprint.set(item.fingerprint, {
          ...item,
          id: nextFindingId++,
          status: 'open',
          created_at: auditedAt,
          resolved_at: null,
          dismissed_reason: null,
          dismissed_at: null,
        });
      }
    }

    const byCode: Record<string, number> = Object.fromEntries(ALL_DETECTOR_CODES.map((c) => [c, 0]));
    const bySeverity: Record<string, number> = Object.fromEntries(ALL_SEVERITIES.map((s) => [s, 0]));
    let totalOpen = 0;
    let totalDismissed = 0;

    for (const f of findingsByFingerprint.values()) {
      if (f.status === 'open') {
        totalOpen += 1;
        byCode[f.detector_code] = (byCode[f.detector_code] || 0) + 1;
        bySeverity[f.severity] = (bySeverity[f.severity] || 0) + 1;
      } else if (f.status === 'dismissed') {
        totalDismissed += 1;
      }
    }

    res.json({
      status: 'completed',
      audited_at: auditedAt,
      elapsed_ms: Math.round((performance.now() - t0) * 100) / 100,
      total_open: totalOpen,
      total_dismissed: totalDismissed,
      total_detected: detected.length,
      by_code: byCode,
      by_severity: bySeverity,
    });
  });

  app.get('/api/music/audit/findings', (req: Request, res: Response) => {
    const rawCode = typeof req.query.code === 'string' ? req.query.code.trim().toUpperCase() : 'ALL';
    const rawSeverity = typeof req.query.severity === 'string' ? req.query.severity.trim().toUpperCase() : 'ALL';
    const rawStatus = typeof req.query.status === 'string' ? req.query.status.trim().toLowerCase() : 'open';
    const q = typeof req.query.q === 'string' ? req.query.q.slice(0, 200) : '';
    const page = Math.max(1, Number(req.query.page || '1') || 1);
    const pageSize = Math.max(1, Math.min(200, Number(req.query.page_size || '50') || 50));

    if (!['open', 'dismissed', 'resolved', 'all'].includes(rawStatus)) {
      res.status(400).json({detail: `Invalid status filter: ${rawStatus}`});
      return;
    }
    if (rawCode !== 'ALL' && !ALL_DETECTOR_CODES.includes(rawCode as DetectorCode)) {
      res.status(400).json({detail: `Invalid detector code filter: ${rawCode}`});
      return;
    }
    if (rawSeverity !== 'ALL' && !ALL_SEVERITIES.includes(rawSeverity as AuditSeverity)) {
      res.status(400).json({detail: `Invalid severity filter: ${rawSeverity}`});
      return;
    }

    const all = Array.from(findingsByFingerprint.values());
    const byCode: Record<string, number> = Object.fromEntries(ALL_DETECTOR_CODES.map((c) => [c, 0]));
    const bySeverity: Record<string, number> = Object.fromEntries(ALL_SEVERITIES.map((s) => [s, 0]));
    const byStatus: Record<string, number> = {open: 0, dismissed: 0, resolved: 0};

    for (const f of all) {
      byStatus[f.status] = (byStatus[f.status] || 0) + 1;
      if (rawStatus === 'all' || f.status === rawStatus) {
        byCode[f.detector_code] = (byCode[f.detector_code] || 0) + 1;
        bySeverity[f.severity] = (bySeverity[f.severity] || 0) + 1;
      }
    }

    const qNorm = q.trim().toLowerCase();
    const sevOrder: Record<AuditSeverity, number> = {HIGH: 0, MEDIUM: 1, LOW: 2};
    const filtered = all
      .filter((f) => (rawStatus === 'all' ? true : f.status === rawStatus))
      .filter((f) => (rawCode === 'ALL' ? true : f.detector_code === rawCode))
      .filter((f) => (rawSeverity === 'ALL' ? true : f.severity === rawSeverity))
      .filter((f) => {
        if (!qNorm) return true;
        return (
          f.summary.toLowerCase().includes(qNorm) ||
          (f.folder_rel_path || '').toLowerCase().includes(qNorm) ||
          JSON.stringify(f.details).toLowerCase().includes(qNorm)
        );
      })
      .sort((a, b) => sevOrder[a.severity] - sevOrder[b.severity] || a.detector_code.localeCompare(b.detector_code) || a.id - b.id);

    const total = filtered.length;
    const totalPages = Math.max(1, Math.ceil(total / pageSize));
    const items = filtered.slice((page - 1) * pageSize, page * pageSize);

    res.json({
      items,
      total,
      page,
      page_size: pageSize,
      total_pages: totalPages,
      filters: {code: rawCode, severity: rawSeverity, status: rawStatus, q},
      counts: {by_code: byCode, by_severity: bySeverity, by_status: byStatus},
    });
  });

  app.post('/api/music/audit/findings/:findingId/dismiss', (req: Request, res: Response) => {
    const id = Number(req.params.findingId);
    const reason = typeof req.body?.reason === 'string' ? req.body.reason.trim().slice(0, 300) : null;
    for (const f of findingsByFingerprint.values()) {
      if (f.id === id) {
        const now = new Date().toISOString();
        f.status = 'dismissed';
        f.dismissed_reason = reason || f.dismissed_reason;
        f.dismissed_at = now;
        f.resolved_at = now;
        res.json(f);
        return;
      }
    }
    res.status(404).json({detail: 'Audit finding not found'});
  });

  app.post('/api/music/audit/findings/:findingId/reopen', (req: Request, res: Response) => {
    const id = Number(req.params.findingId);
    for (const f of findingsByFingerprint.values()) {
      if (f.id === id) {
        f.status = 'open';
        f.dismissed_reason = null;
        f.dismissed_at = null;
        f.resolved_at = null;
        res.json(f);
        return;
      }
    }
    res.status(404).json({detail: 'Audit finding not found'});
  });

  app.get('/api/music/disc-normalization/preview', (req: Request, res: Response) => {
    const rawMode = typeof req.query.mode === 'string' ? req.query.mode.trim().toUpperCase() : 'TAG_ONLY';
    if (rawMode !== 'TAG_ONLY' && rawMode !== 'MATERIALIZE_DISCS') {
      res.status(400).json({detail: `Invalid mode '${rawMode}'`});
      return;
    }
    const mode = rawMode as DiscResolutionMode;
    const onlyActionable = req.query.only_actionable !== 'false';

    const folders = pass1State.getFolders();
    const tracks = pass1State.getTracks();

    const childrenByParent = new Map<string, MusicFolderRecord[]>();
    for (const f of folders) {
      if (f.parent_rel_path) {
        const list = childrenByParent.get(f.parent_rel_path) ?? [];
        list.push(f);
        childrenByParent.set(f.parent_rel_path, list);
      }
    }

    const tracksByCluster = new Map<string, MusicPreviewTrack[]>();
    for (const t of tracks) {
      if (!t.cluster_root_rel_path) continue;
      const list = tracksByCluster.get(t.cluster_root_rel_path) ?? [];
      list.push(t);
      tracksByCluster.set(t.cluster_root_rel_path, list);
    }

    const clusters = folders.filter((f) => f.role === 'ALBUM_ROOT' || f.role === 'BOX_SET_ROOT');
    const plans: Array<Record<string, unknown>> = [];

    for (const cluster of clusters) {
      const children = childrenByParent.get(cluster.rel_path) ?? [];
      const discSubfolders = children.filter(
        (c) => c.role === 'DISC_SUBFOLDER' || extractDiscNumber(c.folder_name) !== null,
      );
      const clusterTracks = tracksByCluster.get(cluster.rel_path) ?? [];
      const knownChildLower = new Set(children.map((c) => c.abs_path.toLowerCase()));
      const plannedDirs = new Set<string>();
      const collisions: string[] = [];
      const subfolderRenames: Array<Record<string, unknown>> = [];

      for (const sf of discSubfolders) {
        const dNo = extractDiscNumber(sf.folder_name);
        if (!dNo) continue;
        const canonName = `Disc ${dNo}`;
        if (sf.folder_name === canonName) {
          plannedDirs.add(sf.abs_path.toLowerCase());
          continue;
        }
        const dstAbs = path.posix.join(path.posix.dirname(sf.abs_path), canonName);
        const dstRel =
          sf.parent_rel_path && sf.parent_rel_path !== '.'
            ? `${sf.parent_rel_path}/${canonName}`
            : canonName;
        const dstKey = dstAbs.toLowerCase();
        if (knownChildLower.has(dstKey) || plannedDirs.has(dstKey)) {
          const warning = `COLLISION: destination '${dstAbs}' already exists`;
          collisions.push(warning);
          subfolderRenames.push({
            folder_id: sf.id,
            current_rel_path: sf.rel_path,
            proposed_rel_path: sf.rel_path,
            current_name: sf.folder_name,
            canonical_name: canonName,
            disc_no: dNo,
            status: 'COLLISION',
            warning,
          });
        } else {
          plannedDirs.add(dstKey);
          subfolderRenames.push({
            folder_id: sf.id,
            current_rel_path: sf.rel_path,
            proposed_rel_path: dstRel,
            current_name: sf.folder_name,
            canonical_name: canonName,
            disc_no: dNo,
            status: 'READY',
            warning: null,
          });
        }
      }

      const observedDiscs = new Set<number>();
      const pairMap = new Map<string, string[]>();
      const trackOps: Array<Record<string, unknown>> = [];

      for (const t of clusterTracks) {
        const inferred = inferDiscTrack(t.filename);
        const dNo = inferred.discNo ?? t.disc_no ?? 1;
        const tNo = t.track_no ?? inferred.trackNo;
        if (dNo) observedDiscs.add(dNo);
        if (dNo && tNo) {
          const pk = `${dNo}:${tNo}`;
          const arr = pairMap.get(pk) ?? [];
          arr.push(t.path);
          pairMap.set(pk, arr);
        }
        const isFlat = cluster.role === 'ALBUM_ROOT' && discSubfolders.length === 0;
        const moveRequired = mode === 'MATERIALIZE_DISCS' && isFlat && observedDiscs.size >= 1;
        const proposedPath = moveRequired
          ? `${cluster.abs_path}/Disc ${dNo}/${t.filename}`
          : t.path;
        trackOps.push({
          track_id: t.id,
          current_path: t.path,
          proposed_path: proposedPath,
          filename: t.filename,
          current_disc_no: t.disc_no,
          proposed_disc_no: dNo,
          proposed_disc_total: Math.max(observedDiscs.size, discSubfolders.length, 1),
          current_track_no: t.track_no,
          proposed_track_no: tNo,
          current_year: t.year,
          proposed_year: cluster.parsed_year ?? t.year,
          current_album: t.album,
          proposed_album: cluster.parsed_album ?? t.album,
          current_album_artist: t.album_artist,
          proposed_album_artist: cluster.parsed_artist ?? t.album_artist,
          move_required: moveRequired,
          status: 'READY',
          warning: null,
          changed_fields: moveRequired ? ['disc_no', 'path'] : [],
        });
      }

      const isFlatMultiDisc =
        cluster.role === 'ALBUM_ROOT' && discSubfolders.length === 0 && observedDiscs.size >= 2;
      const duplicatePairs = Array.from(pairMap.entries())
        .filter(([, paths]) => paths.length > 1)
        .map(([k, paths]) => {
          const [d, tr] = k.split(':').map(Number);
          return {disc_no: d, track_no: tr, track_paths: paths};
        });

      const needsAction =
        subfolderRenames.length > 0 || isFlatMultiDisc || duplicatePairs.length > 0 || collisions.length > 0;

      if (!onlyActionable || needsAction) {
        plans.push({
          cluster_folder_id: cluster.id,
          cluster_rel_path: cluster.rel_path,
          cluster_abs_path: cluster.abs_path,
          role: cluster.role,
          mode,
          is_flat_multi_disc: isFlatMultiDisc,
          disc_total: Math.max(observedDiscs.size, discSubfolders.length, 1),
          unified_album: cluster.parsed_album,
          unified_album_artist: cluster.parsed_artist,
          unified_year: cluster.parsed_year,
          distinct_years_found: cluster.parsed_year ? [cluster.parsed_year] : [],
          year_source: cluster.parsed_year ? 'folder_sovereignty' : null,
          subfolder_renames: subfolderRenames,
          track_ops: trackOps,
          duplicate_pairs: duplicatePairs,
          collisions,
          empty_legacy_folders_to_remove: [],
          needs_action: needsAction,
        });
      }
    }

    res.json({
      summary: {
        mode,
        relocate_files: mode === 'MATERIALIZE_DISCS',
        clusters_analyzed: clusters.length,
        actionable_clusters: plans.length,
        legacy_disc_renames: plans.reduce(
          (sum, p) => sum + ((p.subfolder_renames as unknown[])?.length || 0),
          0,
        ),
        flat_multi_disc_clusters: plans.filter((p) => Boolean(p.is_flat_multi_disc)).length,
        duplicate_pair_clusters: plans.filter(
          (p) => ((p.duplicate_pairs as unknown[])?.length || 0) > 0,
        ).length,
        year_divergence_clusters: 0,
        collision_warnings: plans.reduce(
          (sum, p) => sum + ((p.collisions as unknown[])?.length || 0),
          0,
        ),
      },
      items: plans,
      total: plans.length,
    });
  });
}
