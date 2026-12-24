import type {Express, Request, Response} from 'express';
import path from 'node:path';

export interface PreviewTrack {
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
}

export type ProposalStatus = 'pending' | 'approved' | 'skipped' | 'edited' | 'applied';
export type ProposalStatusFilter = 'all' | ProposalStatus;
export type ProposalKind = 'artist_normalization' | 'album_consolidation';
export type ProposalKindFilter = 'all' | ProposalKind;

export interface Pass2StoreHandle {
  getProposals: () => ProposalRecord[];
  setProposalStatus: (proposalIds: number[], nextStatus: ProposalStatus) => number;
}

export interface ProposalItemRecord {
  id: number;
  proposal_id: number;
  track_id: number | null;
  library_root: string;
  current_path: string;
  proposed_path: string;
  current_artist: string | null;
  proposed_artist: string | null;
  current_album_artist: string | null;
  proposed_album_artist: string | null;
  current_album: string | null;
  proposed_album: string | null;
  current_title: string | null;
  proposed_title: string | null;
  current_year: number | null;
  proposed_year: number | null;
  current_disc_no: number | null;
  proposed_disc_no: number | null;
  current_track_no: number | null;
  proposed_track_no: number | null;
  changed_fields: string[];
}

export interface ProposalRecord {
  id: number;
  scan_run_id: number | null;
  kind: ProposalKind;
  entity_key: string;
  status: ProposalStatus;
  summary: string;
  confidence_score: number;
  provenance_chips: string[];
  target_album_artist: string | null;
  target_album: string | null;
  target_year: number | null;
  batch_eligible: boolean;
  track_count: number;
  folder_count: number;
  is_compilation: boolean;
  is_multi_disc: boolean;
  source_variants: string[];
  musicbrainz_release_id: string | null;
  created_at: string;
  updated_at: string;
  items: ProposalItemRecord[];
}

export interface ArtistAliasEntry {
  id: number;
  canonical_artist_id: number;
  canonical_name: string;
  alias_name: string;
  normalized_alias: string;
  source: string;
  created_at: string;
}

export interface CanonicalArtistLedgerRow {
  canonical_artist_id: number;
  canonical_name: string;
  normalized_key: string;
  variant_count: number;
  aliases: ArtistAliasEntry[];
  updated_at: string;
}

const PROTECTED_ARTISTS: Record<string, string> = {
  acdc: 'AC/DC',
  'simon & garfunkel': 'Simon & Garfunkel',
  'hall & oates': 'Hall & Oates',
  'earth wind & fire': 'Earth, Wind & Fire',
  'crosby stills & nash': 'Crosby, Stills & Nash',
  'tom petty & the heartbreakers': 'Tom Petty & The Heartbreakers',
  'nick cave & the bad seeds': 'Nick Cave & The Bad Seeds',
  'bob marley & the wailers': 'Bob Marley & The Wailers',
  'belle & sebastian': 'Belle & Sebastian',
  'iron & wine': 'Iron & Wine',
  'mumford & sons': 'Mumford & Sons',
  'the xx': 'The xx',
  xx: 'The xx',
};

const VARIOUS_SET = new Set([
  'various artists',
  'various artist',
  'various',
  'va',
  'v.a.',
  'v/a',
  'v a',
  'compilation',
]);

const BRACKET_GUEST_RE =
  /\s*[(\[]\s*(?:feat\.?|ft\.?|featuring|with)\s+([^)\]]+)[)\]]\s*$/i;
const EXPLICIT_GUEST_RE =
  /(?:\s*[,;]\s*|\s+)(feat\.?|ft\.?|featuring|with)\s+(.+)$/i;
const COLLAB_GUEST_RE = /\s+(&|x)\s+(.+)$/i;
const TRAILING_THE_RE = /^(.+?),\s*the$/i;
const ACDC_RE = /^ac\s*[/\\-]\s*dc$/i;
const WINDOWS_ILLEGAL_RE = /[<>:"/\\|?*\x00-\x1f]/g;

function cleanWhitespace(val: string): string {
  return val
    .replace(/[\u2018\u2019]/g, "'")
    .replace(/[\u201c\u201d]/g, '"')
    .replace(/[\u2013\u2014]/g, '-')
    .replace(/\u00a0/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function protectedLookup(val: string): string | null {
  const cleaned = cleanWhitespace(val).toLowerCase();
  if (ACDC_RE.test(cleaned)) return 'AC/DC';
  const key = cleaned.replace(/[,.'"]/g, '').replace(/\s+/g, ' ').trim();
  return PROTECTED_ARTISTS[key] ?? null;
}

function splitGuest(raw: string | null): {
  primary: string;
  wasSplit: boolean;
} {
  if (!raw || !raw.trim()) return {primary: '', wasSplit: false};
  const cleaned = cleanWhitespace(raw);
  if (VARIOUS_SET.has(cleaned.toLowerCase())) {
    return {primary: 'Various Artists', wasSplit: false};
  }
  const prot = protectedLookup(cleaned);
  if (prot) return {primary: prot, wasSplit: false};

  const bMatch = cleaned.match(BRACKET_GUEST_RE);
  if (bMatch && bMatch.index !== undefined) {
    const primary = cleaned.slice(0, bMatch.index).replace(/[\s\-–,;:]+$/, '');
    if (primary) return {primary, wasSplit: true};
  }

  const eMatch = cleaned.match(EXPLICIT_GUEST_RE);
  if (eMatch && eMatch.index !== undefined) {
    const primary = cleaned.slice(0, eMatch.index).replace(/[\s\-–,;:]+$/, '');
    if (primary) return {primary, wasSplit: true};
  }

  const cMatch = cleaned.match(COLLAB_GUEST_RE);
  if (cMatch && cMatch.index !== undefined) {
    const token = cMatch[1].toLowerCase();
    const primary = cleaned.slice(0, cMatch.index).trim();
    const guest = cMatch[2].trim();
    if (token === '&' && /^the\s+/i.test(guest)) {
      return {primary: cleaned, wasSplit: false};
    }
    if (primary.length >= 2 && guest.length >= 2) {
      return {primary, wasSplit: true};
    }
  }

  return {primary: cleaned, wasSplit: false};
}

function normalizeDisplay(raw: string | null): string {
  if (!raw || !raw.trim()) return '';
  const split = splitGuest(raw);
  let val = split.primary;
  if (VARIOUS_SET.has(val.toLowerCase())) return 'Various Artists';
  const prot = protectedLookup(val);
  if (prot) return prot;
  const trailing = val.match(TRAILING_THE_RE);
  if (trailing) {
    val = `The ${trailing[1].trim()}`;
  }
  if (/^the\s+/i.test(val)) {
    val = `The ${val.slice(4)}`;
  }
  return val;
}

function normalizeKey(raw: string | null): string {
  if (!raw || !raw.trim()) return '';
  const cleaned = cleanWhitespace(raw).toLowerCase();
  if (VARIOUS_SET.has(cleaned)) return 'various artists';
  if (protectedLookup(raw) === 'AC/DC') return 'acdc';
  let primary = normalizeDisplay(raw).toLowerCase();
  if (primary.startsWith('the ') && primary.length > 4) {
    primary = primary.slice(4).trim();
  }
  return primary
    .replace(/[^a-z0-9\s]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function sanitizeSegment(val: string | null | undefined, fallback: string): string {
  if (!val || !val.trim()) return fallback;
  const cleaned = cleanWhitespace(val)
    .replace(/[/\\]/g, '-')
    .replace(WINDOWS_ILLEGAL_RE, '')
    .replace(/\s+/g, ' ')
    .replace(/^[\s.]+|[\s.]+$/g, '');
  return cleaned || fallback;
}

function buildTargetPath(
  rootPath: string,
  albumArtist: string,
  album: string,
  year: number | null,
  discNo: number | null,
  trackNo: number | null,
  title: string | null,
  originalPath: string,
): string {
  const ext = path.extname(originalPath).toLowerCase() || '.flac';
  const safeArtist = sanitizeSegment(albumArtist, 'Unknown Artist');
  const safeAlbum = sanitizeSegment(album, 'Untitled Album');
  const albumDir = year ? `${safeAlbum} (${year})` : safeAlbum;
  const discVal = discNo && discNo > 0 ? discNo : 1;
  const trackStr = trackNo && trackNo > 0 ? String(trackNo).padStart(2, '0') : '00';
  const safeTitle = sanitizeSegment(
    title || path.basename(originalPath, ext),
    'Untitled Track',
  );
  const rootClean = rootPath.replace(/[/\\]+$/, '');
  return `${rootClean}/${safeArtist}/${albumDir}/${discVal}-${trackStr} - ${safeTitle}${ext}`;
}

function computeChangedFields(item: Omit<ProposalItemRecord, 'id' | 'proposal_id' | 'changed_fields'>): string[] {
  const changed: string[] = [];
  if (item.current_artist !== item.proposed_artist) changed.push('artist');
  if (item.current_album_artist !== item.proposed_album_artist) changed.push('album_artist');
  if (item.current_album !== item.proposed_album) changed.push('album');
  if (item.current_title !== item.proposed_title) changed.push('title');
  if (item.current_year !== item.proposed_year) changed.push('year');
  if (item.current_disc_no !== item.proposed_disc_no) changed.push('disc_no');
  if (item.current_track_no !== item.proposed_track_no) changed.push('track_no');
  if (item.current_path !== item.proposed_path) changed.push('path');
  return changed;
}

function classifyChange(raw: string | null, target: string): string[] {
  if (!raw || !raw.trim()) return ['missing_album_artist'];
  if (raw === target) return [];
  const reasons: string[] = [];
  const ws = cleanWhitespace(raw);
  if (ws !== raw) reasons.push('whitespace');
  const sp = splitGuest(ws);
  if (sp.wasSplit) reasons.push('feat_split');
  let working = sp.primary;
  if (TRAILING_THE_RE.test(working)) {
    reasons.push('leading_article');
    working = `The ${working.replace(TRAILING_THE_RE, '$1').trim()}`;
  }
  if (working === target) return reasons.length ? reasons : ['whitespace'];
  if (working.toLowerCase() === target.toLowerCase()) {
    reasons.push('casing');
    return reasons;
  }
  if (normalizeKey(working) === normalizeKey(target)) {
    reasons.push('punctuation');
    return reasons;
  }
  reasons.push('fuzzy_match');
  return reasons;
}

function isBatchSafe(changeKinds: Set<string>, confidence: number): boolean {
  if (confidence < 95 || changeKinds.size === 0) return false;
  const allowed = new Set(['whitespace', 'casing', 'feat_split', 'smart_quotes']);
  for (const k of changeKinds) {
    if (!allowed.has(k)) return false;
  }
  return true;
}

export function registerPass2Routes(
  app: Express,
  getTracks: () => PreviewTrack[],
  getLatestRunId: () => number | null,
  getRootPathMap: () => Record<string, string>,
): Pass2StoreHandle {
  let nextCanonicalId = 1;
  let nextAliasId = 1;
  let nextProposalId = 1;
  let nextItemId = 1;

  const canonicalArtists = new Map<
    number,
    {id: number; canonical_name: string; normalized_key: string; updated_at: string}
  >();
  const aliases = new Map<number, ArtistAliasEntry>();
  const proposals = new Map<number, ProposalRecord>();

  function getProposalCounts() {
    let pending = 0;
    let approved = 0;
    let edited = 0;
    let skipped = 0;
    let applied = 0;
    let batchEligiblePending = 0;
    for (const p of proposals.values()) {
      if (p.status === 'pending') {
        pending += 1;
        if (p.batch_eligible && p.confidence_score >= 95) {
          batchEligiblePending += 1;
        }
      } else if (p.status === 'approved') {
        approved += 1;
      } else if (p.status === 'edited') {
        edited += 1;
      } else if (p.status === 'skipped') {
        skipped += 1;
      } else if (p.status === 'applied') {
        applied += 1;
      }
    }
    return {
      all: proposals.size,
      pending,
      approved,
      edited,
      skipped,
      applied,
      batch_eligible_pending: batchEligiblePending,
    };
  }

  function ensureCanonical(name: string): number {
    const cleaned = cleanWhitespace(name);
    const norm = normalizeKey(cleaned) || cleaned.toLowerCase();
    const now = new Date().toISOString();
    for (const c of canonicalArtists.values()) {
      if (c.canonical_name === cleaned || c.normalized_key === norm) {
        c.canonical_name = cleaned;
        c.updated_at = now;
        return c.id;
      }
    }
    const id = nextCanonicalId++;
    canonicalArtists.set(id, {
      id,
      canonical_name: cleaned,
      normalized_key: norm,
      updated_at: now,
    });
    return id;
  }

  function upsertAlias(canonicalName: string, aliasName: string, source = 'user'): ArtistAliasEntry {
    const cleanCanon = cleanWhitespace(canonicalName);
    const cleanAlias = cleanWhitespace(aliasName);
    if (!cleanCanon || !cleanAlias) {
      throw new Error('Both canonical_name and alias_name are required');
    }
    const canonId = ensureCanonical(cleanCanon);
    const normAlias = normalizeKey(cleanAlias) || cleanAlias.toLowerCase();
    const now = new Date().toISOString();

    for (const existing of aliases.values()) {
      if (existing.alias_name === cleanAlias) {
        existing.canonical_artist_id = canonId;
        existing.canonical_name = cleanCanon;
        existing.normalized_alias = normAlias;
        existing.source = source;
        return existing;
      }
    }

    const entry: ArtistAliasEntry = {
      id: nextAliasId++,
      canonical_artist_id: canonId,
      canonical_name: cleanCanon,
      alias_name: cleanAlias,
      normalized_alias: normAlias,
      source,
      created_at: now,
    };
    aliases.set(entry.id, entry);
    return entry;
  }

  function buildAliasLookup(): Map<string, string> {
    const map = new Map<string, string>();
    for (const a of aliases.values()) {
      map.set(cleanWhitespace(a.alias_name).toLowerCase(), a.canonical_name);
      if (a.normalized_alias) {
        map.set(a.normalized_alias, a.canonical_name);
      }
    }
    return map;
  }

  // POST /api/proposals/generate
  app.post('/api/proposals/generate', (req: Request, res: Response) => {
    const body = (req.body || {}) as {
      similarity_threshold?: number;
      use_musicbrainz?: boolean;
      use_acoustid?: boolean;
      preserve_reviewed?: boolean;
    };
    const preserveReviewed = body.preserve_reviewed !== false;
    const tracks = getTracks();
    const runId = getLatestRunId();
    const roots = getRootPathMap();

    if (preserveReviewed) {
      for (const [id, p] of proposals.entries()) {
        if (p.status === 'pending') proposals.delete(id);
      }
    } else {
      proposals.clear();
    }

    if (tracks.length === 0) {
      res.json({
        generated_count: 0,
        artist_proposals_count: 0,
        album_proposals_count: 0,
        musicbrainz_enriched_count: 0,
        acoustid_enriched_count: 0,
        external_enrichment_used: Boolean(body.use_musicbrainz || body.use_acoustid),
        counts: getProposalCounts(),
      });
      return;
    }

    const reviewedKeys = new Set<string>(
      Array.from(proposals.values()).map((p) => p.entity_key),
    );
    const aliasLookup = buildAliasLookup();
    const now = new Date().toISOString();

    let artistCount = 0;
    let albumCount = 0;

    // 1. Artist normalization proposals
    const byArtistKey = new Map<string, {variants: Set<string>; tracks: PreviewTrack[]; canonical: string; matchedAlias: boolean}>();
    for (const t of tracks) {
      const raw = t.album_artist || t.artist || '';
      if (!raw.trim()) continue;
      const lowered = cleanWhitespace(raw).toLowerCase();
      const normKey = normalizeKey(raw);
      if (!normKey || normKey === 'various artists') continue;
      const aliasHit = aliasLookup.get(lowered) || aliasLookup.get(normKey);
      const canonical = aliasHit || normalizeDisplay(raw);
      const cKey = normalizeKey(canonical) || normKey;
      if (!byArtistKey.has(cKey)) {
        byArtistKey.set(cKey, {
          variants: new Set(),
          tracks: [],
          canonical,
          matchedAlias: Boolean(aliasHit),
        });
      }
      const bucket = byArtistKey.get(cKey)!;
      bucket.variants.add(raw);
      bucket.tracks.push(t);
    }

    for (const [cKey, bucket] of byArtistKey.entries()) {
      const entityKey = `artist::${cKey}`;
      if (reviewedKeys.has(entityKey)) continue;

      const changeKinds = new Set<string>();
      const rawItems: Array<Omit<ProposalItemRecord, 'id' | 'proposal_id'>> = [];
      for (const t of bucket.tracks) {
        if (t.album_artist === bucket.canonical) continue;
        for (const ck of classifyChange(t.album_artist || t.artist, bucket.canonical)) {
          changeKinds.add(ck);
        }
        const rootPrefix = roots[t.library_root] || `/music/${t.library_root}`;
        const albDisplay = t.album || path.basename(t.folder_path) || 'Untitled Album';
        const proposedPath = buildTargetPath(
          rootPrefix,
          bucket.canonical,
          albDisplay,
          t.year,
          t.disc_no,
          t.track_no,
          t.title,
          t.path,
        );
        const base = {
          track_id: t.id,
          library_root: t.library_root,
          current_path: t.path,
          proposed_path: proposedPath,
          current_artist: t.artist,
          proposed_artist: t.artist,
          current_album_artist: t.album_artist,
          proposed_album_artist: bucket.canonical,
          current_album: t.album,
          proposed_album: t.album,
          current_title: t.title,
          proposed_title: t.title,
          current_year: t.year,
          proposed_year: t.year,
          current_disc_no: t.disc_no,
          proposed_disc_no: t.disc_no,
          current_track_no: t.track_no,
          proposed_track_no: t.track_no,
        };
        const changed_fields = computeChangedFields(base);
        if (changed_fields.length > 0) {
          rawItems.push({...base, changed_fields});
        }
      }

      if (rawItems.length === 0) continue;
      const pid = nextProposalId++;
      const confidence = bucket.matchedAlias ? 99 : changeKinds.has('fuzzy_match') ? 92 : 97;
      const chips = ['Album Artist normalization'];
      if (bucket.matchedAlias) chips.push('Saved alias rule');
      if (changeKinds.has('feat_split')) chips.push('feat. split');
      if (changeKinds.has('casing')) chips.push('Casing cleanup');
      if (changeKinds.has('whitespace')) chips.push('Whitespace / quotes');
      if (changeKinds.has('leading_article')) chips.push('Leading "The " rule');

      const items: ProposalItemRecord[] = rawItems.map((ri) => ({
        ...ri,
        id: nextItemId++,
        proposal_id: pid,
      }));
      proposals.set(pid, {
        id: pid,
        scan_run_id: runId,
        kind: 'artist_normalization',
        entity_key: entityKey,
        status: 'pending',
        summary: `Normalize Album Artist to ${bucket.canonical} across ${items.length} track${items.length === 1 ? '' : 's'}`,
        confidence_score: confidence,
        provenance_chips: chips,
        target_album_artist: bucket.canonical,
        target_album: null,
        target_year: null,
        batch_eligible: isBatchSafe(changeKinds, confidence),
        track_count: items.length,
        folder_count: new Set(items.map((i) => path.dirname(i.current_path))).size,
        is_compilation: false,
        is_multi_disc: false,
        source_variants: Array.from(bucket.variants).filter((v) => v !== bucket.canonical),
        musicbrainz_release_id: null,
        created_at: now,
        updated_at: now,
        items,
      });
      artistCount += 1;
    }

    // 2. Album consolidation proposals
    const byAlbum = new Map<string, PreviewTrack[]>();
    for (const t of tracks) {
      const albKey = cleanWhitespace(t.album || path.basename(t.folder_path)).toLowerCase();
      const key = `${t.library_root}::${albKey}`;
      if (!byAlbum.has(key)) byAlbum.set(key, []);
      byAlbum.get(key)!.push(t);
    }

    for (const [albKey, group] of byAlbum.entries()) {
      const entityKey = `album::${albKey}`;
      if (reviewedKeys.has(entityKey)) continue;
      const folders = new Set(group.map((t) => t.folder_path));
      const distinctAA = new Set(group.map((t) => (t.album_artist || '').trim() || '(missing)'));
      if (folders.size <= 1 && distinctAA.size <= 1 && !distinctAA.has('(missing)')) {
        continue;
      }

      const targetAA =
        normalizeDisplay(group[0].album_artist || group[0].artist) || 'Unknown Artist';
      const targetAlbum = group[0].album || path.basename(group[0].folder_path) || 'Untitled Album';
      const years = group.map((t) => t.year).filter((y): y is number => y !== null);
      const targetYear = years.length > 0 ? Math.min(...years) : null;
      const rootPrefix = roots[group[0].library_root] || `/music/${group[0].library_root}`;

      const pid = nextProposalId++;
      const items: ProposalItemRecord[] = group.map((t, idx) => {
        const discNo = t.disc_no ?? 1;
        const trackNo = t.track_no ?? idx + 1;
        const proposedPath = buildTargetPath(
          rootPrefix,
          targetAA,
          targetAlbum,
          targetYear,
          discNo,
          trackNo,
          t.title,
          t.path,
        );
        const base = {
          track_id: t.id,
          library_root: t.library_root,
          current_path: t.path,
          proposed_path: proposedPath,
          current_artist: t.artist,
          proposed_artist: t.artist,
          current_album_artist: t.album_artist,
          proposed_album_artist: targetAA,
          current_album: t.album,
          proposed_album: targetAlbum,
          current_title: t.title,
          proposed_title: t.title,
          current_year: t.year,
          proposed_year: targetYear,
          current_disc_no: t.disc_no,
          proposed_disc_no: t.disc_no,
          current_track_no: t.track_no,
          proposed_track_no: trackNo,
        };
        return {
          ...base,
          id: nextItemId++,
          proposal_id: pid,
          changed_fields: computeChangedFields(base),
        };
      });

      const yrStr = targetYear ? ` (${targetYear})` : '';
      const chips: string[] = [];
      if (folders.size > 1) chips.push(`Consolidate ${folders.size} folders`);
      if (distinctAA.has('(missing)')) chips.push('Album Artist backfill');
      if (chips.length === 0) chips.push('Album consolidation');

      proposals.set(pid, {
        id: pid,
        scan_run_id: runId,
        kind: 'album_consolidation',
        entity_key: entityKey,
        status: 'pending',
        summary:
          folders.size > 1
            ? `Merge ${folders.size} fragmented folders into ${targetAA} — ${targetAlbum}${yrStr}`
            : `Uniformly tag ${targetAA} — ${targetAlbum}${yrStr} (${items.length} tracks)`,
        confidence_score: folders.size > 1 ? 91 : 94,
        provenance_chips: chips,
        target_album_artist: targetAA,
        target_album: targetAlbum,
        target_year: targetYear,
        batch_eligible: false,
        track_count: items.length,
        folder_count: folders.size,
        is_compilation: false,
        is_multi_disc: new Set(group.map((t) => t.disc_no || 1)).size > 1,
        source_variants: Array.from(distinctAA).filter((a) => a !== '(missing)'),
        musicbrainz_release_id: null,
        created_at: now,
        updated_at: now,
        items,
      });
      albumCount += 1;
    }

    res.json({
      generated_count: artistCount + albumCount,
      artist_proposals_count: artistCount,
      album_proposals_count: albumCount,
      musicbrainz_enriched_count: 0,
      acoustid_enriched_count: 0,
      external_enrichment_used: Boolean(body.use_musicbrainz || body.use_acoustid),
      counts: getProposalCounts(),
    });
  });

  // GET /api/proposals
  app.get('/api/proposals', (req: Request, res: Response) => {
    const status = (typeof req.query.status === 'string'
      ? req.query.status
      : 'pending') as ProposalStatusFilter;
    const kind = (typeof req.query.kind === 'string'
      ? req.query.kind
      : 'all') as ProposalKindFilter;
    const q = typeof req.query.q === 'string' ? req.query.q.slice(0, 200).trim().toLowerCase() : '';

    let list = Array.from(proposals.values());
    if (status !== 'all') list = list.filter((p) => p.status === status);
    if (kind !== 'all') list = list.filter((p) => p.kind === kind);
    if (q) {
      list = list.filter(
        (p) =>
          p.summary.toLowerCase().includes(q) ||
          (p.target_album_artist || '').toLowerCase().includes(q) ||
          (p.target_album || '').toLowerCase().includes(q) ||
          p.provenance_chips.some((c) => c.toLowerCase().includes(q)) ||
          p.items.some(
            (i) =>
              i.current_path.toLowerCase().includes(q) ||
              i.proposed_path.toLowerCase().includes(q) ||
              (i.current_artist || '').toLowerCase().includes(q),
          ),
      );
    }

    list.sort((a, b) => Number(b.batch_eligible) - Number(a.batch_eligible) || b.confidence_score - a.confidence_score || a.id - b.id);

    res.json({
      items: list,
      total: list.length,
      status,
      kind,
      counts: getProposalCounts(),
    });
  });

  // POST /api/proposals/batch-approve
  app.post('/api/proposals/batch-approve', (req: Request, res: Response) => {
    const body = (req.body || {}) as {proposal_ids?: number[]; min_confidence?: number};
    const threshold = Math.max(95, Number(body.min_confidence || 95));
    const idFilter = Array.isArray(body.proposal_ids) ? new Set(body.proposal_ids) : null;
    const now = new Date().toISOString();
    const approvedIds: number[] = [];
    let skippedIneligible = 0;

    for (const p of proposals.values()) {
      if (p.status !== 'pending') continue;
      if (idFilter && !idFilter.has(p.id)) continue;
      if (!p.batch_eligible || p.confidence_score < threshold) {
        skippedIneligible += 1;
        continue;
      }
      p.status = 'approved';
      p.updated_at = now;
      approvedIds.push(p.id);
      if (p.kind === 'artist_normalization' && p.target_album_artist) {
        for (const v of p.source_variants) {
          if (cleanWhitespace(v) && cleanWhitespace(v) !== p.target_album_artist) {
            upsertAlias(p.target_album_artist, v, 'batch_approve');
          }
        }
      }
    }

    res.json({
      approved_ids: approvedIds,
      approved_count: approvedIds.length,
      skipped_ineligible_count: skippedIneligible,
      counts: getProposalCounts(),
    });
  });

  // PATCH /api/proposals/:id
  app.patch('/api/proposals/:id', (req: Request, res: Response) => {
    const id = Number(req.params.id);
    const existing = proposals.get(id);
    if (!existing) {
      res.status(404).json({detail: 'Proposal not found'});
      return;
    }
    const body = (req.body || {}) as {
      status?: ProposalStatus;
      target_album_artist?: string;
      target_album?: string;
      target_year?: number;
      clear_year?: boolean;
      save_alias?: boolean;
    };

    const roots = getRootPathMap();
    let edited = false;
    if (typeof body.target_album_artist === 'string') {
      const cleaned = cleanWhitespace(body.target_album_artist);
      if (!cleaned) {
        res.status(400).json({detail: 'target_album_artist cannot be empty'});
        return;
      }
      if (cleaned !== existing.target_album_artist) {
        existing.target_album_artist = cleaned;
        edited = true;
      }
    }
    if (typeof body.target_album === 'string') {
      const cleaned = cleanWhitespace(body.target_album);
      if (!cleaned) {
        res.status(400).json({detail: 'target_album cannot be empty'});
        return;
      }
      if (cleaned !== existing.target_album) {
        existing.target_album = cleaned;
        edited = true;
      }
    }
    if (body.clear_year) {
      existing.target_year = null;
      edited = true;
    } else if (typeof body.target_year === 'number' && body.target_year >= 1000 && body.target_year <= 2999) {
      existing.target_year = body.target_year;
      edited = true;
    }

    if (edited) {
      for (const item of existing.items) {
        const effAA = existing.target_album_artist || item.proposed_album_artist || 'Unknown Artist';
        const effAlb = existing.target_album || item.proposed_album || item.current_album || 'Untitled Album';
        const effYr = body.clear_year || body.target_year !== undefined ? existing.target_year : item.proposed_year;
        const rootPrefix = roots[item.library_root] || `/music/${item.library_root}`;
        item.proposed_album_artist = effAA;
        if (existing.kind === 'album_consolidation' || body.target_album !== undefined) {
          item.proposed_album = effAlb;
        }
        item.proposed_year = effYr;
        item.proposed_path = buildTargetPath(
          rootPrefix,
          effAA,
          effAlb,
          effYr,
          item.proposed_disc_no,
          item.proposed_track_no,
          item.proposed_title,
          item.current_path,
        );
        item.changed_fields = computeChangedFields(item);
      }
      const yrStr = existing.target_year ? ` (${existing.target_year})` : '';
      existing.summary =
        existing.kind === 'artist_normalization'
          ? `Normalize Album Artist to ${existing.target_album_artist} (${existing.items.length} tracks)`
          : `Uniformly tag ${existing.target_album_artist || 'Unknown Artist'} — ${existing.target_album || 'Untitled Album'}${yrStr} (${existing.items.length} tracks)`;
    }

    existing.status = body.status || (edited ? 'edited' : existing.status);
    existing.updated_at = new Date().toISOString();

    if (
      body.save_alias !== false &&
      (existing.status === 'approved' || existing.status === 'edited') &&
      existing.kind === 'artist_normalization' &&
      existing.target_album_artist
    ) {
      for (const v of existing.source_variants) {
        if (cleanWhitespace(v) && cleanWhitespace(v) !== existing.target_album_artist) {
          upsertAlias(existing.target_album_artist, v, 'triage');
        }
      }
    }

    res.json(existing);
  });

  // GET /api/aliases
  app.get('/api/aliases', (req: Request, res: Response) => {
    const q = typeof req.query.q === 'string' ? req.query.q.slice(0, 200).trim().toLowerCase() : '';
    const byCanon = new Map<number, ArtistAliasEntry[]>();
    for (const a of aliases.values()) {
      if (!byCanon.has(a.canonical_artist_id)) byCanon.set(a.canonical_artist_id, []);
      byCanon.get(a.canonical_artist_id)!.push(a);
    }

    const rows: CanonicalArtistLedgerRow[] = [];
    let totalAliases = 0;
    for (const c of Array.from(canonicalArtists.values()).sort((a, b) =>
      a.canonical_name.localeCompare(b.canonical_name),
    )) {
      const list = (byCanon.get(c.id) || []).sort((a, b) =>
        a.alias_name.localeCompare(b.alias_name),
      );
      if (q) {
        const hit =
          c.canonical_name.toLowerCase().includes(q) ||
          list.some((a) => a.alias_name.toLowerCase().includes(q));
        if (!hit) continue;
      }
      rows.push({
        canonical_artist_id: c.id,
        canonical_name: c.canonical_name,
        normalized_key: c.normalized_key,
        variant_count: list.length,
        aliases: list,
        updated_at: c.updated_at,
      });
      totalAliases += list.length;
    }

    res.json({
      items: rows,
      total_canonical: rows.length,
      total_aliases: totalAliases,
    });
  });

  // POST /api/aliases
  app.post('/api/aliases', (req: Request, res: Response) => {
    const body = (req.body || {}) as {
      canonical_name?: string;
      alias_name?: string;
      source?: string;
    };
    if (!body.canonical_name?.trim() || !body.alias_name?.trim()) {
      res.status(400).json({detail: 'canonical_name and alias_name are required'});
      return;
    }
    try {
      const created = upsertAlias(body.canonical_name, body.alias_name, body.source || 'user');
      res.status(201).json(created);
    } catch (err) {
      res.status(400).json({detail: err instanceof Error ? err.message : 'Invalid alias'});
    }
  });

  // PATCH /api/aliases/:id
  app.patch('/api/aliases/:id', (req: Request, res: Response) => {
    const id = Number(req.params.id);
    const existing = aliases.get(id);
    if (!existing) {
      res.status(404).json({detail: 'Alias not found'});
      return;
    }
    const body = (req.body || {}) as {canonical_name?: string; alias_name?: string};
    const nextCanon = body.canonical_name ? cleanWhitespace(body.canonical_name) : existing.canonical_name;
    const nextAlias = body.alias_name ? cleanWhitespace(body.alias_name) : existing.alias_name;
    if (!nextCanon || !nextAlias) {
      res.status(400).json({detail: 'canonical_name and alias_name cannot be empty'});
      return;
    }
    const oldCanonId = existing.canonical_artist_id;
    const newCanonId = ensureCanonical(nextCanon);
    existing.canonical_artist_id = newCanonId;
    existing.canonical_name = nextCanon;
    existing.alias_name = nextAlias;
    existing.normalized_alias = normalizeKey(nextAlias) || nextAlias.toLowerCase();

    if (oldCanonId !== newCanonId) {
      const hasOthers = Array.from(aliases.values()).some((a) => a.canonical_artist_id === oldCanonId);
      if (!hasOthers) canonicalArtists.delete(oldCanonId);
    }

    res.json(existing);
  });

  // DELETE /api/aliases/:id
  app.delete('/api/aliases/:id', (req: Request, res: Response) => {
    const id = Number(req.params.id);
    const existing = aliases.get(id);
    if (!existing) {
      res.status(404).json({detail: 'Alias not found'});
      return;
    }
    aliases.delete(id);
    const hasOthers = Array.from(aliases.values()).some(
      (a) => a.canonical_artist_id === existing.canonical_artist_id,
    );
    if (!hasOthers) canonicalArtists.delete(existing.canonical_artist_id);
    res.json({deleted: true});
  });

  return {
    getProposals: () => Array.from(proposals.values()),
    setProposalStatus: (proposalIds: number[], nextStatus: ProposalStatus) => {
      const now = new Date().toISOString();
      let updated = 0;
      for (const pid of proposalIds) {
        const rec = proposals.get(pid);
        if (rec) {
          rec.status = nextStatus;
          rec.updated_at = now;
          updated += 1;
        }
      }
      return updated;
    },
  };
}
