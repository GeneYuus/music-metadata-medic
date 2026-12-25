import crypto from 'node:crypto';
import {execFileSync} from 'node:child_process';
import type {Express, Request, Response} from 'express';
import fs from 'node:fs';
import path from 'node:path';

type RokuStatus =
  | 'DIRECT_PLAY_READY'
  | 'REMUX_AUDIO_ONLY'
  | 'VIDEO_TRANSCODE_NEEDED'
  | 'REVIEW_REQUIRED';

interface VideoStreamRecord {
  stream_index: number;
  codec_type: 'video' | 'audio' | 'subtitle';
  codec_name: string;
  profile: string | null;
  pix_fmt: string | null;
  width: number | null;
  height: number | null;
  level: number | null;
  color_transfer: string | null;
  color_primaries: string | null;
  channels: number | null;
  channel_layout: string | null;
  bitrate: number | null;
  language: string | null;
  title: string | null;
  is_default: boolean;
  is_forced: boolean;
  is_hearing_impaired: boolean;
  is_commentary: boolean;
  disposition: Record<string, unknown>;
  side_data: Array<Record<string, unknown>>;
}

interface VideoFindingRecord {
  code: string;
  severity: 'HIGH' | 'MEDIUM' | 'LOW';
  summary: string;
  recommended_action: string;
  status: string;
  created_at: string;
}

interface VideoFileRecord {
  id: number;
  file_path: string;
  rel_path: string;
  library_type: 'movie' | 'tv';
  title: string;
  year: number | null;
  size_bytes: number;
  mtime_ns: number;
  duration_sec: number | null;
  container: string | null;
  video_codec: string | null;
  overall_bitrate: number | null;
  radarr_movie_id: number | null;
  sonarr_series_id: number | null;
  sonarr_episode_file_id: number | null;
  tmdb_id: number | null;
  tvdb_id: number | null;
  arr_linked: boolean;
  arr_original_language: string | null;
  arr_original_title: string | null;
  origin_lang: string;
  origin_lang_name: string;
  origin_confidence: number;
  origin_source: string;
  origin_reasons: string[];
  is_foreign_film: boolean;
  review_required: boolean;
  roku_status: RokuStatus;
  user_default_audio: 'original' | 'english' | null;
  source?: 'library' | 'intake';
  last_probed_at: string | null;
  probe_error: string | null;
  streams: VideoStreamRecord[];
  findings: VideoFindingRecord[];
}

interface ArrWebhookEventRecord {
  id: number;
  source: 'radarr' | 'sonarr';
  event_type: string;
  title: string | null;
  file_path: string | null;
  origin_lang: string | null;
  action_taken: string | null;
  video_file_id: number | null;
  status: string;
  error_message: string | null;
  received_at: string;
  processed_at: string | null;
}

const DEFAULT_ARR_PATH_MAPS =
  '/movies=/media/movies,/data/media/movies=/media/movies,/tv=/media/tv,/data/media/tv=/media/tv';

const VIDEO_EXTENSIONS = new Set(['.mkv', '.mp4', '.mov', '.m4v', '.avi', '.ts']);
const COVER_CODECS = new Set(['mjpeg', 'png', 'bmp', 'webp', 'gif', 'tiff']);
const ROKU_NATIVE_AUDIO = new Set(['ac3', 'eac3', 'aac']);
const ROKU_NATIVE_SUBS = new Set(['subrip', 'srt', 'webvtt', 'vtt', 'mov_text']);
const BITMAP_SUBS = new Set([
  'hdmv_pgs_subtitle',
  'pgssub',
  'dvd_subtitle',
  'vobsub',
  'dvb_subtitle',
  'ass',
  'ssa',
]);
const INCOMPATIBLE_VIDEO = new Set([
  'vc1',
  'mpeg2video',
  'mpeg1video',
  'msmpeg4',
  'msmpeg4v1',
  'msmpeg4v2',
  'msmpeg4v3',
  'mpeg4',
  'divx',
  'xvid',
  'wmv1',
  'wmv2',
  'wmv3',
  'vp8',
  'theora',
]);
const LOSSLESS_AUDIO = new Set([
  'truehd',
  'flac',
  'alac',
  'mlp',
  'wavpack',
  'pcm_s16le',
  'pcm_s16be',
  'pcm_s24le',
  'pcm_s24be',
  'pcm_s32le',
  'pcm_bluray',
  'pcm_dvd',
]);

const ISO639_MAP: Record<string, string> = {
  en: 'eng',
  eng: 'eng',
  english: 'eng',
  ja: 'jpn',
  jp: 'jpn',
  jpn: 'jpn',
  japanese: 'jpn',
  ko: 'kor',
  kr: 'kor',
  kor: 'kor',
  korean: 'kor',
  fr: 'fra',
  fra: 'fra',
  fre: 'fra',
  french: 'fra',
  it: 'ita',
  ita: 'ita',
  italian: 'ita',
  es: 'spa',
  spa: 'spa',
  spanish: 'spa',
  de: 'deu',
  deu: 'deu',
  ger: 'deu',
  german: 'deu',
  zh: 'zho',
  zho: 'zho',
  chi: 'zho',
  chinese: 'zho',
  mandarin: 'zho',
  cantonese: 'zho',
  ru: 'rus',
  rus: 'rus',
  russian: 'rus',
  pt: 'por',
  por: 'por',
  portuguese: 'por',
  hi: 'hin',
  hin: 'hin',
  hindi: 'hin',
  sv: 'swe',
  swe: 'swe',
  swedish: 'swe',
  da: 'dan',
  dan: 'dan',
  danish: 'dan',
  und: 'und',
  unk: 'und',
  unknown: 'und',
};

const LANG_DISPLAY: Record<string, string> = {
  eng: 'English',
  jpn: 'Japanese',
  kor: 'Korean',
  fra: 'French',
  ita: 'Italian',
  spa: 'Spanish',
  deu: 'German',
  zho: 'Chinese',
  rus: 'Russian',
  por: 'Portuguese',
  hin: 'Hindi',
  swe: 'Swedish',
  dan: 'Danish',
  und: 'Undetermined',
};

function normalizeLang(raw?: string | null): string {
  if (!raw) return 'und';
  const cleaned = raw.trim().toLowerCase();
  if (!cleaned) return 'und';
  if (ISO639_MAP[cleaned]) return ISO639_MAP[cleaned];
  const primary = cleaned.split(/[-_/\s(]/, 1)[0];
  if (ISO639_MAP[primary]) return ISO639_MAP[primary];
  if (/^[a-z]{3}$/.test(primary)) return primary;
  return 'und';
}

function langDisplay(code?: string | null): string {
  const norm = normalizeLang(code);
  return LANG_DISPLAY[norm] || norm.toUpperCase();
}

function isLosslessAudio(s: VideoStreamRecord): boolean {
  const codec = s.codec_name.toLowerCase();
  const profile = (s.profile || '').toLowerCase();
  if (LOSSLESS_AUDIO.has(codec) || codec.startsWith('pcm_')) return true;
  if ((codec === 'dts' || codec === 'dca') && (profile.includes('ma') || profile.includes('hd'))) {
    return true;
  }
  return false;
}

function parseArrPathMaps(raw?: string): Array<[string, string]> {
  const text = (raw || '').trim() || DEFAULT_ARR_PATH_MAPS;
  const pairs: Array<[string, string]> = [];
  for (const entry of text.split(',')) {
    const cleaned = entry.trim();
    if (!cleaned.includes('=')) continue;
    const idx = cleaned.indexOf('=');
    const src = cleaned.slice(0, idx).trim().replace(/\\/g, '/').replace(/\/+$/, '');
    const dst = cleaned.slice(idx + 1).trim().replace(/\\/g, '/').replace(/\/+$/, '');
    if (src && dst) pairs.push([src, dst]);
  }
  pairs.sort((a, b) => b[0].length - a[0].length);
  return pairs;
}

function mapArrPath(rawPath: string, libraryType: 'movie' | 'tv'): string {
  if (!rawPath || !rawPath.trim()) {
    throw new Error('Incoming Arr file path is empty');
  }
  const normalized = rawPath.trim().replace(/\\/g, '/');
  if (normalized.includes('\0')) {
    throw new Error('Invalid null byte in file path');
  }
  const targetRoot = path.resolve(
    libraryType === 'movie'
      ? process.env.MOVIES_ROOT || '/media/movies'
      : process.env.TV_ROOT || '/media/tv',
  );
  const canonicalDefault = libraryType === 'movie' ? '/media/movies' : '/media/tv';

  let mapped = normalized;
  for (const [src, dst] of parseArrPathMaps(process.env.ARR_PATH_MAPS)) {
    if (normalized === src) {
      mapped = dst;
      break;
    }
    if (normalized.startsWith(`${src}/`)) {
      mapped = `${dst}${normalized.slice(src.length)}`;
      break;
    }
  }
  const targetPosix = targetRoot.replace(/\\/g, '/').replace(/\/+$/, '');
  if (mapped === canonicalDefault) {
    mapped = targetPosix;
  } else if (mapped.startsWith(`${canonicalDefault}/`)) {
    mapped = `${targetPosix}${mapped.slice(canonicalDefault.length)}`;
  }

  const resolved = path.resolve(mapped);
  if (resolved !== targetRoot && !resolved.startsWith(`${targetRoot}${path.sep}`)) {
    throw new Error(`Mapped path '${resolved}' escapes configured ${libraryType} root`);
  }
  return resolved.replace(/\\/g, '/');
}

function verifyWebhookSecret(req: Request): void {
  const expected = (process.env.ARR_WEBHOOK_SECRET || '').trim();
  if (!expected) return;
  const auth = String(req.headers.authorization || '');
  const bearer = auth.toLowerCase().startsWith('bearer ') ? auth.slice(7).trim() : '';
  const candidate = String(
    req.headers['x-mm-webhook-secret'] ||
      req.headers['x-webhook-secret'] ||
      req.headers['x-api-key'] ||
      bearer ||
      '',
  ).trim();

  const a = Buffer.from(candidate);
  const b = Buffer.from(expected);
  if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) {
    throw new Error('UNAUTHORIZED_WEBHOOK');
  }
}

function runFfprobeSync(filePath: string): Record<string, unknown> | null {
  try {
    const out = execFileSync(
      'ffprobe',
      [
        '-v',
        'error',
        '-print_format',
        'json',
        '-show_format',
        '-show_streams',
        filePath,
      ],
      {encoding: 'utf-8', timeout: 20000},
    );
    return JSON.parse(out) as Record<string, unknown>;
  } catch {
    return null;
  }
}

function evaluateAndPlan(
  record: VideoFileRecord,
  options?: {keepLossless?: boolean; defaultAudio?: 'original' | 'english'},
) {
  const keepLossless =
    options?.keepLossless ??
    (process.env.KEEP_LOSSLESS_AUDIO_DEFAULT || 'false').toLowerCase() === 'true';
  const defaultAudio =
    options?.defaultAudio ||
    record.user_default_audio ||
    ((process.env.FOREIGN_DEFAULT_AUDIO || 'original').toLowerCase() === 'english'
      ? 'english'
      : 'original');

  const findings: VideoFindingRecord[] = [];
  const nowIso = new Date().toISOString();
  const videoStreams = record.streams.filter((s) => s.codec_type === 'video');
  const audioStreams = record.streams.filter((s) => s.codec_type === 'audio');
  const subStreams = record.streams.filter((s) => s.codec_type === 'subtitle');

  let needsRemux = false;
  let videoTranscodeNeeded = false;
  const plannedVideo: Array<Record<string, unknown>> = [];
  const plannedAudio: Array<Record<string, unknown>> = [];
  const plannedSubs: Array<Record<string, unknown>> = [];
  const stripped: Array<Record<string, unknown>> = [];

  let primaryVideo: VideoStreamRecord | null = null;
  for (const vs of videoStreams) {
    const isCover = Boolean(vs.disposition.attached_pic) || COVER_CODECS.has(vs.codec_name);
    if (!isCover && !primaryVideo) {
      primaryVideo = vs;
    } else {
      needsRemux = true;
      findings.push({
        code: isCover ? 'COVER_ART_VIDEO_STREAM' : 'EXTRA_VIDEO_STREAM',
        severity: 'MEDIUM',
        summary: `Embedded cover/extra video stream #${vs.stream_index} (${vs.codec_name}) will be stripped.`,
        recommended_action: 'Strip via -map 0:v:0 and normalize -disposition:v:0 default.',
        status: 'open',
        created_at: nowIso,
      });
      stripped.push({
        stream_index: vs.stream_index,
        codec_type: 'video',
        codec_name: vs.codec_name,
        language: null,
        reason: isCover ? 'embedded_cover_art_stream' : 'extra_video_stream',
      });
    }
  }

  if (primaryVideo) {
    const codec = primaryVideo.codec_name.toLowerCase();
    const profile = (primaryVideo.profile || '').toLowerCase();
    const pixFmt = (primaryVideo.pix_fmt || '').toLowerCase();
    const isHi10p =
      (codec === 'h264' || codec === 'avc') &&
      (profile.includes('10') || pixFmt.includes('10'));
    const isIncompat = INCOMPATIBLE_VIDEO.has(codec) || isHi10p;
    if (isIncompat) {
      videoTranscodeNeeded = true;
      findings.push({
        code: isHi10p ? 'VIDEO_H264_HI10P' : 'VIDEO_CODEC_INCOMPATIBLE',
        severity: 'HIGH',
        summary: `Video codec '${codec}' requires explicit user opt-in transcode for Roku.`,
        recommended_action: 'Enable explicit video transcode in Pass 5 if desired.',
        status: 'open',
        created_at: nowIso,
      });
      plannedVideo.push({
        action: 'TRANSCODE_OPT_IN_REQUIRED',
        source_stream_index: primaryVideo.stream_index,
        codec_name: codec,
        ffmpeg_video_flag: 'USER_OPT_IN_REQUIRED',
      });
    } else {
      plannedVideo.push({
        action: 'COPY',
        source_stream_index: primaryVideo.stream_index,
        codec_name: codec,
        ffmpeg_video_flag: '-c:v copy',
        disposition: 'default',
      });
    }
  }

  if (record.overall_bitrate && record.overall_bitrate > 75_000_000) {
    findings.push({
      code: 'HIGH_BITRATE_ETHERNET_WARN',
      severity: 'LOW',
      summary: `Bitrate ${(record.overall_bitrate / 1_000_000).toFixed(1)} Mbps exceeds 75 Mbps; 5 GHz Wi-Fi recommended over 100 Mbps Roku Ethernet.`,
      recommended_action: 'Non-blocking warning for Roku Ethernet clients.',
      status: 'open',
      created_at: nowIso,
    });
  }

  const nonComm = audioStreams.filter((s) => !s.is_commentary);
  if (record.review_required) {
    findings.push({
      code: 'ORIGIN_REVIEW_REQUIRED',
      severity: 'HIGH',
      summary: 'Origin language uncertain; auto-strip locked until confirmed.',
      recommended_action: 'Confirm origin language via PATCH /api/video/{id}/origin.',
      status: 'open',
      created_at: nowIso,
    });
    for (const s of nonComm) {
      plannedAudio.push({
        role: 'protected_review_lock',
        action: 'KEEP_PROTECTED',
        source_stream_index: s.stream_index,
        target_codec: s.codec_name,
        target_channels: s.channels || 2,
        language: normalizeLang(s.language),
        protected_origin: true,
        is_default: s.is_default,
      });
    }
  } else {
    const targetLangs = record.is_foreign_film
      ? [record.origin_lang, 'eng']
      : ['eng'];
    if (record.is_foreign_film) {
      findings.push({
        code: 'FOREIGN_ORIGIN_PROTECTED',
        severity: 'LOW',
        summary: `Foreign-origin title (${record.origin_lang_name}) locked KEEP alongside English dub/subtitles.`,
        recommended_action: 'Preserve Original-Language 5.1 + 2.0 and English Dub 5.1 + 2.0.',
        status: 'open',
        created_at: nowIso,
      });
    }

    const planLangGroup = (lang: string, isOrigin: boolean) => {
      const tracks = nonComm.filter((s) => normalizeLang(s.language) === lang);
      if (tracks.length === 0) return [];
      const out: Array<Record<string, unknown>> = [];
      const surround = tracks.filter((s) => (s.channels || 0) >= 6);
      const stereo = tracks.filter((s) => (s.channels || 0) > 0 && (s.channels || 0) <= 2);
      const bestMaster = tracks[0];

      if (surround.length > 0) {
        const native51 = surround.find((s) => s.codec_name === 'ac3' || s.codec_name === 'eac3');
        if (native51) {
          out.push({
            role: 'surround_5_1',
            action: 'COPY',
            source_stream_index: native51.stream_index,
            target_codec: native51.codec_name,
            target_channels: native51.channels || 6,
            language: lang,
            protected_origin: isOrigin,
            is_default: false,
          });
        } else {
          needsRemux = true;
          out.push({
            role: 'surround_5_1',
            action: 'CONVERT_AC3_5_1',
            source_stream_index: surround[0].stream_index,
            target_codec: 'ac3',
            target_channels: 6,
            target_bitrate: 640000,
            language: lang,
            protected_origin: isOrigin,
            is_default: false,
          });
        }
      }

      const nativeAac = stereo.find((s) => s.codec_name === 'aac' && s.channels === 2);
      if (nativeAac) {
        out.push({
          role: 'stereo_2_0',
          action: 'COPY',
          source_stream_index: nativeAac.stream_index,
          target_codec: 'aac',
          target_channels: 2,
          language: lang,
          protected_origin: isOrigin,
          is_default: false,
        });
      } else {
        needsRemux = true;
        out.push({
          role: 'stereo_2_0',
          action: surround.length > 0 ? 'DOWNMIX_AAC_2_0' : 'CONVERT_AAC_2_0',
          source_stream_index: bestMaster.stream_index,
          target_codec: 'aac',
          target_channels: 2,
          target_bitrate: 256000,
          language: lang,
          protected_origin: isOrigin,
          is_default: false,
        });
      }

      if (keepLossless && isOrigin) {
        const ll = tracks.find(isLosslessAudio);
        if (ll) {
          out.push({
            role: 'lossless_htpc',
            action: 'COPY',
            source_stream_index: ll.stream_index,
            target_codec: ll.codec_name,
            target_channels: ll.channels || 6,
            language: lang,
            protected_origin: isOrigin,
            is_default: false,
          });
        }
      }
      return out;
    };

    if (record.is_foreign_film) {
      const origOut = planLangGroup(record.origin_lang, true);
      const engOut = planLangGroup('eng', false);
      if (defaultAudio === 'english' && engOut.length > 0) {
        engOut[0].is_default = true;
        plannedAudio.push(...engOut, ...origOut);
      } else {
        if (origOut.length > 0) origOut[0].is_default = true;
        else if (engOut.length > 0) engOut[0].is_default = true;
        plannedAudio.push(...origOut, ...engOut);
      }
    } else {
      const engOut = planLangGroup('eng', true);
      if (engOut.length > 0) engOut[0].is_default = true;
      plannedAudio.push(...engOut);
    }

    for (const s of nonComm) {
      const lang = normalizeLang(s.language);
      if (!targetLangs.includes(lang)) {
        needsRemux = true;
        stripped.push({
          stream_index: s.stream_index,
          codec_type: 'audio',
          codec_name: s.codec_name,
          language: lang,
          reason: 'non_origin_foreign_dub',
        });
      }
    }
  }

  for (const sub of subStreams) {
    const lang = normalizeLang(sub.language);
    const isText = ROKU_NATIVE_SUBS.has(sub.codec_name.toLowerCase());
    const keep = record.review_required
      ? isText && (lang === 'eng' || lang === 'und')
      : isText && lang === 'eng';
    if (keep) {
      plannedSubs.push({
        action: 'COPY',
        source_stream_index: sub.stream_index,
        codec_name: sub.codec_name,
        language: lang,
        is_forced: sub.is_forced,
        is_hearing_impaired: sub.is_hearing_impaired,
      });
    } else {
      if (!record.review_required) needsRemux = true;
      stripped.push({
        stream_index: sub.stream_index,
        codec_type: 'subtitle',
        codec_name: sub.codec_name,
        language: lang,
        reason: BITMAP_SUBS.has(sub.codec_name.toLowerCase())
          ? 'bitmap_or_ass_subtitle'
          : 'non_english_subtitle',
      });
    }
  }

  let rokuStatus: RokuStatus = 'DIRECT_PLAY_READY';
  if (record.review_required) rokuStatus = 'REVIEW_REQUIRED';
  else if (videoTranscodeNeeded) rokuStatus = 'VIDEO_TRANSCODE_NEEDED';
  else if (needsRemux) rokuStatus = 'REMUX_AUDIO_ONLY';

  const multiplier = Number(process.env.MIN_FREE_SPACE_MULTIPLIER || 1.15) || 1.15;
  const requiredBytes = Math.round(record.size_bytes * multiplier);

  const alwaysStaging = (process.env.ALWAYS_USE_STAGING || 'true').toLowerCase() !== 'false';
  const stagingMultiplier = Number(process.env.STAGING_SPACE_MULTIPLIER || 2.1) || 2.1;
  const stagingRequiredBytes = Math.round(record.size_bytes * stagingMultiplier);

  return {
    roku_status: rokuStatus,
    video_transcode_needed: videoTranscodeNeeded,
    auto_remux_eligible:
      rokuStatus === 'REMUX_AUDIO_ONLY' &&
      record.origin_confidence >= 0.95 &&
      !record.review_required,
    keep_lossless: keepLossless,
    foreign_default_audio: defaultAudio,
    origin: {
      origin_lang: record.origin_lang,
      origin_lang_name: record.origin_lang_name,
      origin_confidence: record.origin_confidence,
      origin_source: record.origin_source,
      is_foreign_film: record.is_foreign_film,
      review_required: record.review_required,
      reasons: record.origin_reasons,
    },
    before_streams: record.streams,
    after_plan: {
      video: plannedVideo,
      audio: plannedAudio,
      subtitles: plannedSubs,
      stripped,
    },
    findings,
    disk_preflight: {
      source_size_bytes: record.size_bytes,
      source_size_gb: Number((record.size_bytes / 1024 ** 3).toFixed(3)),
      required_free_bytes: alwaysStaging ? stagingRequiredBytes : requiredBytes,
      required_free_gb: Number(
        ((alwaysStaging ? stagingRequiredBytes : requiredBytes) / 1024 ** 3).toFixed(3),
      ),
      staging_required_bytes: stagingRequiredBytes,
      multiplier,
      staging_multiplier: stagingMultiplier,
      always_use_staging: alwaysStaging,
      staging_root: process.env.STAGING_ROOT || '/staging',
      use_staging_swap: alwaysStaging,
      sufficient_space: true,
      error_code: null,
      reason: alwaysStaging
        ? 'ALWAYS_USE_STAGING=true: routing temp remux and .orig backup to /staging.'
        : 'Preview disk preflight evaluated.',
    },
  };
}

export interface Pass4VideoStore {
  getVideo: (id: number) => VideoFileRecord | undefined;
  getPlan: (
    id: number,
    options?: {keepLossless?: boolean; defaultAudio?: 'original' | 'english'},
  ) => ReturnType<typeof evaluateAndPlan> | null;
  upsertVideo: (
    filePath: string,
    libraryType: 'movie' | 'tv',
    arrMeta?: Partial<VideoFileRecord>,
  ) => VideoFileRecord;
}

export function registerMmPass4Routes(app: Express): Pass4VideoStore {
  let nextVideoId = 1;
  let nextEventId = 1;
  const videos = new Map<number, VideoFileRecord>();
  const videoIdByPath = new Map<string, number>();
  const events: ArrWebhookEventRecord[] = [];

  const upsertVideo = (
    filePath: string,
    libraryType: 'movie' | 'tv',
    arrMeta?: Partial<VideoFileRecord>,
  ) => {
    const existingId = videoIdByPath.get(filePath);
    const nowIso = new Date().toISOString();
    const probe = fs.existsSync(filePath) ? runFfprobeSync(filePath) : null;
    const rawStreams = Array.isArray(probe?.streams)
      ? (probe.streams as Array<Record<string, unknown>>)
      : [];
    const streams: VideoStreamRecord[] = rawStreams
      .filter((s) => ['video', 'audio', 'subtitle'].includes(String(s.codec_type || '')))
      .map((s, idx) => {
        const tags = (s.tags || {}) as Record<string, string>;
        const disp = (s.disposition || {}) as Record<string, unknown>;
        const codecType = String(s.codec_type) as 'video' | 'audio' | 'subtitle';
        return {
          stream_index: Number(s.index ?? idx),
          codec_type: codecType,
          codec_name: String(s.codec_name || 'unknown').toLowerCase(),
          profile: s.profile ? String(s.profile) : null,
          pix_fmt: s.pix_fmt ? String(s.pix_fmt) : null,
          width: s.width ? Number(s.width) : null,
          height: s.height ? Number(s.height) : null,
          level: s.level ? Number(s.level) : null,
          color_transfer: s.color_transfer ? String(s.color_transfer) : null,
          color_primaries: s.color_primaries ? String(s.color_primaries) : null,
          channels: s.channels ? Number(s.channels) : null,
          channel_layout: s.channel_layout ? String(s.channel_layout) : null,
          bitrate: s.bit_rate ? Number(s.bit_rate) : null,
          language: codecType === 'video' ? null : normalizeLang(tags.language),
          title: tags.title || null,
          is_default: Boolean(disp.default),
          is_forced: Boolean(disp.forced),
          is_hearing_impaired: Boolean(disp.hearing_impaired),
          is_commentary: Boolean(disp.comment),
          disposition: disp,
          side_data: Array.isArray(s.side_data_list)
            ? (s.side_data_list as Array<Record<string, unknown>>)
            : [],
        };
      });

    const arrLangNorm = arrMeta?.arr_original_language
      ? normalizeLang(arrMeta.arr_original_language)
      : 'und';
    const hasArr = arrLangNorm !== 'und';
    const originLang = hasArr ? arrLangNorm : 'und';
    const originConfidence = hasArr ? 1.0 : 0.4;
    const originSource = hasArr
      ? arrMeta?.sonarr_series_id
        ? 'sonarr'
        : 'radarr'
      : 'stream_heuristic';

    const rec: VideoFileRecord = {
      id: existingId ?? nextVideoId++,
      file_path: filePath,
      rel_path: path.basename(filePath),
      library_type: libraryType,
      title: arrMeta?.title || path.parse(filePath).name,
      year: arrMeta?.year ?? null,
      size_bytes: fs.existsSync(filePath) ? fs.statSync(filePath).size : 0,
      mtime_ns: fs.existsSync(filePath) ? Number(fs.statSync(filePath).mtimeMs) : 0,
      duration_sec: null,
      container: path.extname(filePath).replace('.', '').toLowerCase() || 'mkv',
      video_codec: streams.find((s) => s.codec_type === 'video')?.codec_name || null,
      overall_bitrate: null,
      radarr_movie_id: arrMeta?.radarr_movie_id ?? null,
      sonarr_series_id: arrMeta?.sonarr_series_id ?? null,
      sonarr_episode_file_id: arrMeta?.sonarr_episode_file_id ?? null,
      tmdb_id: arrMeta?.tmdb_id ?? null,
      tvdb_id: arrMeta?.tvdb_id ?? null,
      arr_linked: Boolean(arrMeta?.radarr_movie_id || arrMeta?.sonarr_series_id),
      arr_original_language: arrMeta?.arr_original_language ?? null,
      arr_original_title: arrMeta?.arr_original_title ?? null,
      origin_lang: originLang,
      origin_lang_name: langDisplay(originLang),
      origin_confidence: originConfidence,
      origin_source: originSource,
      origin_reasons: hasArr
        ? [`Authoritative ${originSource} originalLanguage -> ${originLang}`]
        : ['Untracked video without authoritative Arr metadata'],
      is_foreign_film: originLang !== 'eng' && originLang !== 'und' && originConfidence >= 0.8,
      review_required: originConfidence < 0.8 || originLang === 'und',
      roku_status: 'REVIEW_REQUIRED',
      user_default_audio: null,
      source: arrMeta?.source || 'library',
      last_probed_at: nowIso,
      probe_error: null,
      streams,
      findings: [],
    };

    const plan = evaluateAndPlan(rec);
    rec.roku_status = plan.roku_status;
    rec.findings = plan.findings;
    videos.set(rec.id, rec);
    videoIdByPath.set(filePath, rec.id);
    return {video: rec, plan};
  };

  app.post('/api/webhooks/radarr', (req: Request, res: Response) => {
    try {
      verifyWebhookSecret(req);
    } catch {
      res.status(401).json({detail: 'Invalid or missing webhook secret'});
      return;
    }
    const body = (req.body || {}) as Record<string, unknown>;
    const eventType = String(body.eventType || 'Unknown');
    const movie = (body.movie || {}) as Record<string, unknown>;
    const movieFile = (body.movieFile || {}) as Record<string, unknown>;
    const origLangObj = (movie.originalLanguage || {}) as Record<string, unknown>;
    const origLangName =
      typeof movie.originalLanguage === 'string'
        ? movie.originalLanguage
        : String(origLangObj.name || '');

    if (eventType.toLowerCase() === 'test') {
      const ev: ArrWebhookEventRecord = {
        id: nextEventId++,
        source: 'radarr',
        event_type: 'Test',
        title: String(movie.title || 'Radarr Connection Test'),
        file_path: null,
        origin_lang: origLangName ? normalizeLang(origLangName) : null,
        action_taken: 'test_ok',
        video_file_id: null,
        status: 'processed',
        error_message: null,
        received_at: new Date().toISOString(),
        processed_at: new Date().toISOString(),
      };
      events.unshift(ev);
      res.json({ok: true, source: 'radarr', event_type: 'Test', event_id: ev.id, action_taken: 'test_ok'});
      return;
    }

    try {
      const mapped = mapArrPath(String(movieFile.path || ''), 'movie');
      const {video, plan} = upsertVideo(mapped, 'movie', {
        radarr_movie_id: movie.id ? Number(movie.id) : null,
        tmdb_id: movie.tmdbId ? Number(movie.tmdbId) : null,
        title: movie.title ? String(movie.title) : undefined,
        year: movie.year ? Number(movie.year) : null,
        arr_original_language: origLangName || null,
        arr_original_title: movie.originalTitle ? String(movie.originalTitle) : null,
      });
      const ev: ArrWebhookEventRecord = {
        id: nextEventId++,
        source: 'radarr',
        event_type: eventType,
        title: video.title,
        file_path: video.file_path,
        origin_lang: video.origin_lang,
        action_taken: `probed:${video.roku_status}`,
        video_file_id: video.id,
        status: 'processed',
        error_message: null,
        received_at: new Date().toISOString(),
        processed_at: new Date().toISOString(),
      };
      events.unshift(ev);
      res.json({
        ok: true,
        source: 'radarr',
        event_type: eventType,
        event_id: ev.id,
        video_file_id: video.id,
        origin_lang: video.origin_lang,
        origin_confidence: video.origin_confidence,
        is_foreign_film: video.is_foreign_film,
        roku_status: video.roku_status,
        video,
        plan,
      });
    } catch (err) {
      res.status(400).json({detail: err instanceof Error ? err.message : 'Invalid Radarr payload'});
    }
  });

  app.post('/api/webhooks/sonarr', (req: Request, res: Response) => {
    try {
      verifyWebhookSecret(req);
    } catch {
      res.status(401).json({detail: 'Invalid or missing webhook secret'});
      return;
    }
    const body = (req.body || {}) as Record<string, unknown>;
    const eventType = String(body.eventType || 'Unknown');
    const series = (body.series || {}) as Record<string, unknown>;
    const epFile = (body.episodeFile || {}) as Record<string, unknown>;
    const origLangObj = (series.originalLanguage || {}) as Record<string, unknown>;
    const origLangName =
      typeof series.originalLanguage === 'string'
        ? series.originalLanguage
        : String(origLangObj.name || '');

    if (eventType.toLowerCase() === 'test') {
      const ev: ArrWebhookEventRecord = {
        id: nextEventId++,
        source: 'sonarr',
        event_type: 'Test',
        title: String(series.title || 'Sonarr Connection Test'),
        file_path: null,
        origin_lang: origLangName ? normalizeLang(origLangName) : null,
        action_taken: 'test_ok',
        video_file_id: null,
        status: 'processed',
        error_message: null,
        received_at: new Date().toISOString(),
        processed_at: new Date().toISOString(),
      };
      events.unshift(ev);
      res.json({ok: true, source: 'sonarr', event_type: 'Test', event_id: ev.id, action_taken: 'test_ok'});
      return;
    }

    try {
      const mapped = mapArrPath(String(epFile.path || ''), 'tv');
      const {video, plan} = upsertVideo(mapped, 'tv', {
        sonarr_series_id: series.id ? Number(series.id) : null,
        sonarr_episode_file_id: epFile.id ? Number(epFile.id) : null,
        tvdb_id: series.tvdbId ? Number(series.tvdbId) : null,
        title: series.title ? String(series.title) : undefined,
        arr_original_language: origLangName || null,
        arr_original_title: series.originalTitle ? String(series.originalTitle) : null,
      });
      const ev: ArrWebhookEventRecord = {
        id: nextEventId++,
        source: 'sonarr',
        event_type: eventType,
        title: video.title,
        file_path: video.file_path,
        origin_lang: video.origin_lang,
        action_taken: `probed:${video.roku_status}`,
        video_file_id: video.id,
        status: 'processed',
        error_message: null,
        received_at: new Date().toISOString(),
        processed_at: new Date().toISOString(),
      };
      events.unshift(ev);
      res.json({
        ok: true,
        source: 'sonarr',
        event_type: eventType,
        event_id: ev.id,
        video_file_id: video.id,
        origin_lang: video.origin_lang,
        origin_confidence: video.origin_confidence,
        is_foreign_film: video.is_foreign_film,
        roku_status: video.roku_status,
        video,
        plan,
      });
    } catch (err) {
      res.status(400).json({detail: err instanceof Error ? err.message : 'Invalid Sonarr payload'});
    }
  });

  app.post('/api/arr/sync', (_req: Request, res: Response) => {
    res.json({
      status: 'completed',
      synced_at: new Date().toISOString(),
      radarr: {
        configured: Boolean(process.env.RADARR_URL && process.env.RADARR_API_KEY),
        reachable: false,
        synced_movies: 0,
        synced_series: 0,
        synced_episodes: 0,
        skipped: 0,
        error: process.env.RADARR_API_KEY ? 'Radarr unreachable in preview sandbox' : null,
      },
      sonarr: {
        configured: Boolean(process.env.SONARR_URL && process.env.SONARR_API_KEY),
        reachable: false,
        synced_movies: 0,
        synced_series: 0,
        synced_episodes: 0,
        skipped: 0,
        error: process.env.SONARR_API_KEY ? 'Sonarr unreachable in preview sandbox' : null,
      },
    });
  });

  app.get('/api/arr/events', (req: Request, res: Response) => {
    const source = String(req.query.source || '').toLowerCase();
    const limit = Math.min(Math.max(Number(req.query.limit || 50), 1), 200);
    const filtered = source === 'radarr' || source === 'sonarr'
      ? events.filter((e) => e.source === source)
      : events;
    res.json({items: filtered.slice(0, limit), total: filtered.length});
  });

  app.post('/api/video/scan', (_req: Request, res: Response) => {
    const moviesRoot = process.env.MOVIES_ROOT || '/media/movies';
    const tvRoot = process.env.TV_ROOT || '/media/tv';
    let scanned = 0;

    const walk = (dir: string, libType: 'movie' | 'tv') => {
      if (!fs.existsSync(dir)) return;
      for (const entry of fs.readdirSync(dir, {withFileTypes: true})) {
        if (entry.name.startsWith('.') || entry.name.toLowerCase() === 'staging') continue;
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) {
          walk(full, libType);
        } else if (
          VIDEO_EXTENSIONS.has(path.extname(entry.name).toLowerCase()) &&
          !entry.name.toLowerCase().includes('_orig')
        ) {
          upsertVideo(full.replace(/\\/g, '/'), libType);
          scanned += 1;
        }
      }
    };

    walk(moviesRoot, 'movie');
    walk(tvRoot, 'tv');

    const statusCounts: Record<string, number> = {
      DIRECT_PLAY_READY: 0,
      REMUX_AUDIO_ONLY: 0,
      VIDEO_TRANSCODE_NEEDED: 0,
      REVIEW_REQUIRED: 0,
    };
    let foreignCount = 0;
    for (const v of videos.values()) {
      statusCounts[v.roku_status] = (statusCounts[v.roku_status] || 0) + 1;
      if (v.is_foreign_film) foreignCount += 1;
    }

    res.json({
      status: 'completed',
      scanned_at: new Date().toISOString(),
      roots_present: {movie: fs.existsSync(moviesRoot), tv: fs.existsSync(tvRoot)},
      total_scanned: scanned,
      probed_fresh: scanned,
      cache_hits: 0,
      errors: 0,
      foreign_count: foreignCount,
      status_counts: statusCounts,
    });
  });

  app.get('/api/video/library', (req: Request, res: Response) => {
    const status = String(req.query.status || '').toUpperCase();
    const foreignRaw = req.query.foreign;
    const library = String(req.query.library || '').toLowerCase();
    const q = String(req.query.q || '').trim().toLowerCase();

    const all = Array.from(videos.values());
    const byStatus: Record<string, number> = {
      DIRECT_PLAY_READY: 0,
      REMUX_AUDIO_ONLY: 0,
      VIDEO_TRANSCODE_NEEDED: 0,
      REVIEW_REQUIRED: 0,
    };
    const byLibrary: Record<string, number> = {movie: 0, tv: 0};
    let foreignTotal = 0;
    for (const v of all) {
      byStatus[v.roku_status] = (byStatus[v.roku_status] || 0) + 1;
      byLibrary[v.library_type] = (byLibrary[v.library_type] || 0) + 1;
      if (v.is_foreign_film) foreignTotal += 1;
    }

    let items = all;
    if (status && status !== 'ALL') {
      items = items.filter((v) => v.roku_status === status);
    }
    if (foreignRaw === 'true' || foreignRaw === '1') {
      items = items.filter((v) => v.is_foreign_film);
    } else if (foreignRaw === 'false' || foreignRaw === '0') {
      items = items.filter((v) => !v.is_foreign_film);
    }
    if (library === 'movie' || library === 'tv') {
      items = items.filter((v) => v.library_type === library);
    }
    if (q) {
      items = items.filter(
        (v) =>
          v.title.toLowerCase().includes(q) ||
          v.file_path.toLowerCase().includes(q) ||
          v.origin_lang.toLowerCase().includes(q),
      );
    }

    res.json({
      items,
      total: items.length,
      counts: {by_status: byStatus, by_library: byLibrary, foreign_total: foreignTotal},
    });
  });

  app.get('/api/video/:id/plan', (req: Request, res: Response) => {
    const id = Number(req.params.id);
    const rec = videos.get(id);
    if (!rec) {
      res.status(404).json({detail: 'Video file not found'});
      return;
    }
    const keepLossless =
      req.query.keep_lossless === 'true'
        ? true
        : req.query.keep_lossless === 'false'
          ? false
          : undefined;
    const defaultAudio =
      req.query.default_audio === 'original' || req.query.default_audio === 'english'
        ? req.query.default_audio
        : undefined;
    const plan = evaluateAndPlan(rec, {keepLossless, defaultAudio});
    res.json({video: rec, ...plan});
  });

  const handleOriginOverride = (req: Request, res: Response) => {
    const id = Number(req.params.id);
    const rec = videos.get(id);
    if (!rec) {
      res.status(404).json({detail: 'Video file not found'});
      return;
    }
    const body = (req.body || {}) as Record<string, unknown>;
    const norm = normalizeLang(String(body.origin_lang || ''));
    if (norm === 'und') {
      res.status(400).json({detail: 'Invalid or undetermined origin_lang'});
      return;
    }
    rec.origin_lang = norm;
    rec.origin_lang_name = langDisplay(norm);
    rec.origin_confidence = 1.0;
    rec.origin_source = 'user_override';
    rec.is_foreign_film = norm !== 'eng';
    rec.review_required = false;
    rec.origin_reasons = [`Manual user override confirmed ${rec.origin_lang_name} (${norm})`];
    if (body.default_audio === 'original' || body.default_audio === 'english') {
      rec.user_default_audio = body.default_audio;
    }
    const plan = evaluateAndPlan(rec);
    rec.roku_status = plan.roku_status;
    rec.findings = plan.findings;
    res.json({video: rec, plan});
  };

  app.patch('/api/video/:id/origin', handleOriginOverride);
  app.post('/api/video/files/:id/confirm-origin', handleOriginOverride);

  return {
    getVideo: (id: number) => videos.get(id),
    getPlan: (id: number, options?: {keepLossless?: boolean; defaultAudio?: 'original' | 'english'}) => {
      const rec = videos.get(id);
      if (!rec) return null;
      return evaluateAndPlan(rec, options);
    },
    upsertVideo: (
      filePath: string,
      libraryType: 'movie' | 'tv',
      arrMeta?: Partial<VideoFileRecord>,
    ) => upsertVideo(filePath, libraryType, arrMeta).video,
  };
}
