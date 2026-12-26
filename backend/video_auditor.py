from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from .config import RuntimeSettings, get_settings
from .db import chunk_ids, db_session, db_write_session, get_db_path, init_db
from .foreign_detector import (
    OriginClassification,
    classify_video_origin,
    is_lossless_audio_stream,
    language_display_name,
    normalize_language_code,
    read_nfo_metadata,
)

VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mkv", ".mp4", ".m4v", ".avi", ".ts"})
COVER_VIDEO_CODECS: frozenset[str] = frozenset({"mjpeg", "png", "bmp", "webp", "gif", "tiff"})
ROKU_NATIVE_AUDIO_CODECS: frozenset[str] = frozenset({"ac3", "eac3", "aac"})
ROKU_NATIVE_SUBTITLE_CODECS: frozenset[str] = frozenset({"subrip", "srt", "webvtt", "vtt", "mov_text"})
BITMAP_OR_BLOCKER_SUBTITLE_CODECS: frozenset[str] = frozenset(
    {"hdmv_pgs_subtitle", "pgssub", "dvd_subtitle", "vobsub", "dvb_subtitle", "ass", "ssa"}
)
INCOMPATIBLE_VIDEO_CODECS: frozenset[str] = frozenset(
    {
        "vc1",
        "mpeg2video",
        "mpeg1video",
        "msmpeg4",
        "msmpeg4v1",
        "msmpeg4v2",
        "msmpeg4v3",
        "mpeg4",
        "divx",
        "xvid",
        "wmv1",
        "wmv2",
        "wmv3",
        "vp8",
        "theora",
    }
)

HIGH_BITRATE_WARN_BPS = 75_000_000  # > 75 Mbps warns Roku 100 Mbps Ethernet users

COMMENTARY_RE = re.compile(
    r"\b(commentary|director'?s?\s*comment|cast\s*comment|audio\s*description|descriptive|isolated\s*score|trivia)\b",
    re.I,
)
SDH_RE = re.compile(r"\b(sdh|cc|closed\s*caption|hearing\s*impaired|\bhi\b)\b", re.I)
FORCED_RE = re.compile(r"\b(forced|signs?\s*(&|and)?\s*songs?)\b", re.I)
YEAR_RE = re.compile(r"[\(\[\.\s]((?:19|20)\d{2})[\)\]\.\s]")

ProbeFn = Callable[[Path], dict[str, Any]]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_int(val: Any) -> Optional[int]:
    if val is None or val == "":
        return None
    try:
        return int(float(str(val).strip()))
    except (TypeError, ValueError):
        return None


def _safe_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return float(str(val).strip())
    except (TypeError, ValueError):
        return None


def should_skip_video_path(path: Path, *, staging_root: Optional[Path] = None) -> bool:
    """Skip /staging, _orig rollback backups, macOS AppleDouble ._* and hidden entries."""
    name = path.name
    if not name or name.startswith("._") or name.startswith("."):
        return True
    lower = name.lower()
    if lower in {".ds_store", "thumbs.db"}:
        return True
    if ".orig" in lower or path.stem.lower().endswith("_orig") or "_orig." in lower:
        return True
    for part in path.parts:
        p_low = part.lower()
        if p_low == "staging" or part.startswith("."):
            return True
    if staging_root is not None:
        try:
            path.resolve().relative_to(staging_root.resolve())
            return True
        except (ValueError, OSError):
            pass
    return False


def infer_title_and_year(file_path: Path, library_type: str) -> tuple[str, Optional[int]]:
    """Extract a clean display title and optional release year from folder/filename."""
    stem = file_path.stem
    parent_name = file_path.parent.name
    target = parent_name if library_type == "movie" and parent_name else stem
    if library_type == "tv" and re.match(r"^season\s*\d+$", parent_name, re.I):
        show_name = file_path.parent.parent.name
        target = f"{show_name} - {stem}" if show_name else stem

    year_match = YEAR_RE.search(f" {target} ")
    year = int(year_match.group(1)) if year_match else None
    clean_title = target
    if year_match:
        clean_title = target[: year_match.start()].strip(" -._([")
    if not clean_title:
        clean_title = stem
    clean_title = re.sub(r"[._]+", " ", clean_title).strip()
    if clean_title.lower() in {"movies", "tv", "media", ""}:
        clean_title = re.sub(r"[._]+", " ", stem).strip()
    return clean_title, year


def run_ffprobe(file_path: Path, *, timeout: float = 30.0) -> dict[str, Any]:
    """Invoke ffprobe via list-based subprocess (never shell=True) and return parsed JSON."""
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        raise RuntimeError("ffprobe binary is not installed or not on PATH")

    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(file_path),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or "").strip()[:300]
        raise RuntimeError(f"ffprobe exited {proc.returncode}: {err or 'unknown error'}")
    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"ffprobe returned invalid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("ffprobe payload must be a JSON object")
    return payload


def parse_ffprobe_payload(
    payload: dict[str, Any],
    *,
    file_path: Path,
    fallback_size_bytes: int = 0,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Normalize raw ffprobe JSON into video_files metadata and structured video_streams rows."""
    fmt = payload.get("format") if isinstance(payload.get("format"), dict) else {}
    raw_streams = payload.get("streams") if isinstance(payload.get("streams"), list) else []

    size_bytes = _safe_int(fmt.get("size")) or fallback_size_bytes or 0
    duration_sec = _safe_float(fmt.get("duration"))
    overall_bitrate = _safe_int(fmt.get("bit_rate"))
    if overall_bitrate is None and size_bytes > 0 and duration_sec and duration_sec > 0:
        overall_bitrate = int((size_bytes * 8) / duration_sec)

    container_raw = str(fmt.get("format_name") or "").strip().lower()
    suffix = file_path.suffix.lstrip(".").lower()
    if "matroska" in container_raw:
        container = "mkv"
    elif "mp4" in container_raw or "mov" in container_raw:
        container = suffix if suffix in {"mp4", "m4v"} else "mp4"
    elif "avi" in container_raw:
        container = "avi"
    elif "mpegts" in container_raw:
        container = "ts"
    else:
        container = suffix or container_raw or "unknown"

    parsed_streams: list[dict[str, Any]] = []
    primary_video_codec: Optional[str] = None

    for idx_fallback, raw in enumerate(raw_streams):
        if not isinstance(raw, dict):
            continue
        codec_type = str(raw.get("codec_type") or "").strip().lower()
        if codec_type not in {"video", "audio", "subtitle"}:
            continue
        codec_name = str(raw.get("codec_name") or "").strip().lower() or "unknown"
        stream_index = _safe_int(raw.get("index"))
        if stream_index is None:
            stream_index = idx_fallback

        tags = raw.get("tags") if isinstance(raw.get("tags"), dict) else {}
        tags_lower = {str(k).lower(): str(v) for k, v in tags.items() if v is not None}
        disp = raw.get("disposition") if isinstance(raw.get("disposition"), dict) else {}
        side_data = raw.get("side_data_list") if isinstance(raw.get("side_data_list"), list) else []

        title = tags_lower.get("title") or tags_lower.get("handler_name")
        if title and title.strip().lower() in {"videohandler", "soundhandler", "subtitlehandler"}:
            title = None

        raw_lang = tags_lower.get("language")
        language = normalize_language_code(raw_lang) if codec_type in {"audio", "subtitle"} else None

        is_default = bool(disp.get("default"))
        is_forced = bool(disp.get("forced")) or (
            codec_type == "subtitle" and bool(title and FORCED_RE.search(title))
        )
        is_hi = bool(disp.get("hearing_impaired")) or (
            codec_type == "subtitle" and bool(title and SDH_RE.search(title))
        )
        is_commentary = bool(disp.get("comment")) or bool(disp.get("visual_impaired")) or (
            codec_type == "audio" and bool(title and COMMENTARY_RE.search(title))
        )

        bitrate = _safe_int(raw.get("bit_rate")) or _safe_int(tags_lower.get("bps")) or _safe_int(
            tags_lower.get("bps-eng")
        )
        level = _safe_int(raw.get("level"))
        channels = _safe_int(raw.get("channels"))
        channel_layout = str(raw.get("channel_layout") or "").strip() or None
        profile = str(raw.get("profile") or "").strip() or None
        pix_fmt = str(raw.get("pix_fmt") or "").strip().lower() or None
        width = _safe_int(raw.get("width"))
        height = _safe_int(raw.get("height"))
        color_transfer = str(raw.get("color_transfer") or "").strip().lower() or None
        color_primaries = str(raw.get("color_primaries") or "").strip().lower() or None

        is_attached_pic = bool(disp.get("attached_pic")) or (
            codec_type == "video" and codec_name in COVER_VIDEO_CODECS
        )
        if codec_type == "video" and not is_attached_pic and primary_video_codec is None:
            primary_video_codec = codec_name

        parsed_streams.append(
            {
                "stream_index": stream_index,
                "codec_type": codec_type,
                "stream_type": codec_type,
                "codec_name": codec_name,
                "profile": profile,
                "pix_fmt": pix_fmt,
                "width": width,
                "height": height,
                "level": level,
                "color_transfer": color_transfer,
                "color_primaries": color_primaries,
                "channels": channels,
                "channel_layout": channel_layout,
                "bitrate": bitrate,
                "language": language,
                "title": title,
                "is_default": is_default,
                "is_forced": is_forced,
                "is_hearing_impaired": is_hi,
                "is_commentary": is_commentary,
                "disposition": disp,
                "side_data": side_data,
            }
        )

    file_meta = {
        "size_bytes": size_bytes,
        "duration_sec": duration_sec,
        "container": container,
        "overall_bitrate": overall_bitrate,
        "video_codec": primary_video_codec,
    }
    return file_meta, parsed_streams


def _is_cover_art_stream(stream: dict[str, Any]) -> bool:
    if stream.get("codec_type") != "video":
        return False
    disp = stream.get("disposition") if isinstance(stream.get("disposition"), dict) else {}
    codec = str(stream.get("codec_name") or "").lower()
    return bool(disp.get("attached_pic")) or codec in COVER_VIDEO_CODECS


def _check_video_stream_roku_compat(stream: dict[str, Any]) -> tuple[bool, Optional[str], Optional[str]]:
    """
    Evaluate primary video stream against Roku 4K/1080p Direct Play Matrix.
    Returns (is_roku_native, blocker_code, blocker_summary).
    """
    codec = str(stream.get("codec_name") or "").lower()
    profile = str(stream.get("profile") or "").lower()
    pix_fmt = str(stream.get("pix_fmt") or "").lower()
    level = _safe_int(stream.get("level"))
    color_transfer = str(stream.get("color_transfer") or "").lower()
    side_data = stream.get("side_data") if isinstance(stream.get("side_data"), list) else []

    if codec in INCOMPATIBLE_VIDEO_CODECS:
        return (
            False,
            "VIDEO_CODEC_INCOMPATIBLE",
            f"Video codec '{codec}' is not Roku Direct Play compatible (explicit user opt-in transcode required).",
        )

    if codec in {"h264", "avc"}:
        if "10" in profile or "hi10" in profile or "10le" in pix_fmt or "10be" in pix_fmt or "p010" in pix_fmt:
            return (
                False,
                "VIDEO_H264_HI10P",
                f"H.264 10-bit ({profile or pix_fmt}) cannot Direct Play on Roku (explicit user opt-in transcode required).",
            )
        if level is not None and level > 51:
            return (
                False,
                "VIDEO_LEVEL_UNSUPPORTED",
                f"H.264 level {level / 10:.1f} exceeds Roku maximum Level 5.1.",
            )
        return True, None, None

    if codec in {"hevc", "h265"}:
        hevc_level = (level / 30.0) if (level is not None and level > 20) else (level / 10.0 if level is not None else None)
        if hevc_level is not None and hevc_level > 5.15:
            return (
                False,
                "VIDEO_LEVEL_UNSUPPORTED",
                f"HEVC level {hevc_level:.1f} exceeds Roku maximum Level 5.1.",
            )
        # Check Dolby Vision Profile 7 without HDR10 base fallback
        for sd in side_data:
            if not isinstance(sd, dict):
                continue
            sd_type = str(sd.get("side_data_type") or "").lower()
            dv_profile = _safe_int(sd.get("dv_profile"))
            if dv_profile == 7 or ("dovi" in sd_type and dv_profile == 7):
                compat_id = _safe_int(sd.get("bl_signal_compatibility_id"))
                has_hdr10_fallback = (compat_id == 1) or (color_transfer == "smpte2084")
                if not has_hdr10_fallback:
                    return (
                        False,
                        "VIDEO_DV_PROFILE_7_NO_FALLBACK",
                        "Dolby Vision Profile 7 detected without HDR10 base-layer fallback (Roku incompatible).",
                    )
        return True, None, None

    if codec == "av1":
        return True, None, None

    return (
        False,
        "VIDEO_CODEC_INCOMPATIBLE",
        f"Unrecognized video codec '{codec}' flagged for explicit transcode review.",
    )


def _audio_quality_rank(stream: dict[str, Any]) -> tuple[int, int, int, int]:
    """Higher tuple = better master source for conversion/downmixing."""
    channels = _safe_int(stream.get("channels")) or 0
    lossless = 1 if is_lossless_audio_stream(stream) else 0
    codec = str(stream.get("codec_name") or "").lower()
    codec_rank = {
        "truehd": 90,
        "dts": 80,
        "dca": 80,
        "flac": 75,
        "pcm_s24le": 72,
        "eac3": 65,
        "ac3": 60,
        "aac": 50,
    }.get(codec, 40)
    bitrate = _safe_int(stream.get("bitrate")) or 0
    return (channels, lossless, codec_rank, bitrate)


def _plan_language_audio_pair(
    lang: str,
    streams: list[dict[str, Any]],
    *,
    is_protected_origin: bool,
    keep_lossless: bool,
) -> tuple[list[dict[str, Any]], set[int], list[dict[str, Any]], bool]:
    """
    Build Roku-ready output audio entries for a single language (`eng` or foreign `origin_lang`).
    Returns (planned_outputs, kept_source_indices, findings, needs_remux).
    """
    if not streams:
        return [], set(), [], False

    lang_label = language_display_name(lang)
    planned: list[dict[str, Any]] = []
    kept_source_indices: set[int] = set()
    findings: list[dict[str, Any]] = []
    needs_remux = False

    surround_streams = [s for s in streams if (_safe_int(s.get("channels")) or 0) >= 6]
    stereo_or_mono = [s for s in streams if 0 < (_safe_int(s.get("channels")) or 0) <= 2]
    all_sorted = sorted(streams, key=_audio_quality_rank, reverse=True)
    best_master = all_sorted[0]

    # 1. Surround 5.1 track (whenever surround exists in this language)
    if surround_streams:
        native_51 = [
            s
            for s in surround_streams
            if str(s.get("codec_name") or "").lower() in {"ac3", "eac3"}
            and (_safe_int(s.get("channels")) or 0) == 6
        ]
        native_surround = native_51 or [
            s
            for s in surround_streams
            if str(s.get("codec_name") or "").lower() in {"ac3", "eac3"}
        ]
        if native_surround:
            chosen_51 = sorted(native_surround, key=_audio_quality_rank, reverse=True)[0]
            kept_source_indices.add(int(chosen_51["stream_index"]))
            planned.append(
                {
                    "role": "surround_5_1",
                    "action": "COPY",
                    "source_stream_index": int(chosen_51["stream_index"]),
                    "source_codec": chosen_51["codec_name"],
                    "target_codec": chosen_51["codec_name"],
                    "target_channels": _safe_int(chosen_51.get("channels")) or 6,
                    "target_bitrate": chosen_51.get("bitrate"),
                    "language": lang,
                    "title": f"{lang_label} 5.1 ({str(chosen_51['codec_name']).upper()})",
                    "protected_origin": is_protected_origin,
                    "is_default": False,
                    "reason": "Native Roku-compatible AC3/EAC3 5.1 stream copied losslessly",
                }
            )
        else:
            src_51 = sorted(surround_streams, key=_audio_quality_rank, reverse=True)[0]
            needs_remux = True
            findings.append(
                {
                    "code": "AUDIO_INCOMPATIBLE_CODEC",
                    "severity": "HIGH",
                    "summary": (
                        f"{lang_label} surround stream #{src_51['stream_index']} uses "
                        f"'{src_51['codec_name']}' (not Roku-native); convert to AC3 5.1 640k."
                    ),
                    "recommended_action": f"Convert {lang_label} master to AC3 5.1 (640 kbps).",
                }
            )
            planned.append(
                {
                    "role": "surround_5_1",
                    "action": "CONVERT_AC3_5_1",
                    "source_stream_index": int(src_51["stream_index"]),
                    "source_codec": src_51["codec_name"],
                    "target_codec": "ac3",
                    "target_channels": 6,
                    "target_bitrate": 640_000,
                    "language": lang,
                    "title": f"{lang_label} 5.1 (AC3 640k)",
                    "protected_origin": is_protected_origin,
                    "is_default": False,
                    "reason": f"Convert {src_51['codec_name']} master to Roku-native AC3 5.1 640k",
                }
            )

    # 2. Stereo 2.0 AAC track (copy clean AAC 2.0 if present, else downmix from highest-quality master)
    native_aac_20 = [
        s
        for s in stereo_or_mono
        if str(s.get("codec_name") or "").lower() == "aac"
        and (_safe_int(s.get("channels")) or 0) == 2
    ]
    native_stereo_any = [
        s
        for s in stereo_or_mono
        if str(s.get("codec_name") or "").lower() in ROKU_NATIVE_AUDIO_CODECS
    ]
    if native_aac_20:
        chosen_20 = sorted(native_aac_20, key=_audio_quality_rank, reverse=True)[0]
        kept_source_indices.add(int(chosen_20["stream_index"]))
        planned.append(
            {
                "role": "stereo_2_0",
                "action": "COPY",
                "source_stream_index": int(chosen_20["stream_index"]),
                "source_codec": chosen_20["codec_name"],
                "target_codec": "aac",
                "target_channels": 2,
                "target_bitrate": chosen_20.get("bitrate"),
                "language": lang,
                "title": f"{lang_label} Stereo (AAC 2.0)",
                "protected_origin": is_protected_origin,
                "is_default": False,
                "reason": "Native Roku-compatible AAC 2.0 stereo stream copied losslessly",
            }
        )
    elif not surround_streams and native_stereo_any:
        # Pure stereo/mono source already in Roku-native AC3/EAC3/AAC
        chosen_20 = sorted(native_stereo_any, key=_audio_quality_rank, reverse=True)[0]
        kept_source_indices.add(int(chosen_20["stream_index"]))
        ch_count = _safe_int(chosen_20.get("channels")) or 2
        planned.append(
            {
                "role": "stereo_2_0",
                "action": "COPY",
                "source_stream_index": int(chosen_20["stream_index"]),
                "source_codec": chosen_20["codec_name"],
                "target_codec": chosen_20["codec_name"],
                "target_channels": ch_count,
                "target_bitrate": chosen_20.get("bitrate"),
                "language": lang,
                "title": f"{lang_label} {'Stereo' if ch_count == 2 else f'{ch_count}.0'} ({str(chosen_20['codec_name']).upper()})",
                "protected_origin": is_protected_origin,
                "is_default": False,
                "reason": "Native Roku-compatible stereo/mono stream copied losslessly",
            }
        )
    else:
        needs_remux = True
        if surround_streams:
            findings.append(
                {
                    "code": "AUDIO_MISSING_STEREO_2_0",
                    "severity": "MEDIUM",
                    "summary": f"{lang_label} is missing an AAC 2.0 stereo track for TV/mobile Roku Direct Play.",
                    "recommended_action": f"Downmix {lang_label} master (#{best_master['stream_index']}) to AAC 2.0 (256 kbps).",
                }
            )
        else:
            findings.append(
                {
                    "code": "AUDIO_INCOMPATIBLE_CODEC",
                    "severity": "HIGH",
                    "summary": f"{lang_label} stereo stream #{best_master['stream_index']} uses '{best_master['codec_name']}'; convert to AAC 2.0 256k.",
                    "recommended_action": f"Convert {lang_label} stream to AAC 2.0 (256 kbps).",
                }
            )
        planned.append(
            {
                "role": "stereo_2_0",
                "action": "DOWNMIX_AAC_2_0" if surround_streams else "CONVERT_AAC_2_0",
                "source_stream_index": int(best_master["stream_index"]),
                "source_codec": best_master["codec_name"],
                "target_codec": "aac",
                "target_channels": 2,
                "target_bitrate": 256_000,
                "language": lang,
                "title": f"{lang_label} Stereo (AAC 2.0 256k)",
                "protected_origin": is_protected_origin,
                "is_default": False,
                "reason": f"Generate Roku-compatible AAC 2.0 256k downmix from {best_master['codec_name']} master",
            }
        )

    # 3. Optional lossless HTPC passthrough retention (default False per user preference)
    if keep_lossless:
        lossless_candidates = [s for s in streams if is_lossless_audio_stream(s)]
        if lossless_candidates:
            best_ll = sorted(lossless_candidates, key=_audio_quality_rank, reverse=True)[0]
            if int(best_ll["stream_index"]) not in kept_source_indices:
                kept_source_indices.add(int(best_ll["stream_index"]))
                planned.append(
                    {
                        "role": "lossless_htpc",
                        "action": "COPY",
                        "source_stream_index": int(best_ll["stream_index"]),
                        "source_codec": best_ll["codec_name"],
                        "target_codec": best_ll["codec_name"],
                        "target_channels": _safe_int(best_ll.get("channels")) or 6,
                        "target_bitrate": best_ll.get("bitrate"),
                        "language": lang,
                        "title": f"{lang_label} Lossless ({str(best_ll['codec_name']).upper()})",
                        "protected_origin": is_protected_origin,
                        "is_default": False,
                        "reason": "Optional HTPC lossless master preserved per user toggle",
                    }
                )

    # Any extra source tracks in this language not copied directly will be stripped
    for s in streams:
        if int(s["stream_index"]) not in kept_source_indices:
            needs_remux = True

    return planned, kept_source_indices, findings, needs_remux


def compute_disk_preflight(
    file_path: Path,
    size_bytes: int,
    *,
    settings: Optional[RuntimeSettings] = None,
) -> dict[str, Any]:
    """
    Check free space on target drive and /staging:
      - Default (ALWAYS_USE_STAGING=True): route BOTH temp output and .orig backup to /staging
        and require staging_free >= 2.1 * source_size (abort with INSUFFICIENT_DISK_SPACE if not).
      - Opt-out (ALWAYS_USE_STAGING=False): allow beside-source temp output only when
        target_drive_free >= 1.15 * source_size; otherwise auto-route to /staging requiring
        staging_free >= 2.1 * source_size.
    """
    cfg = settings or get_settings()
    multiplier = cfg.min_free_space_multiplier
    staging_multiplier = getattr(cfg, "staging_space_multiplier", 2.1)
    always_staging = bool(getattr(cfg, "always_use_staging", True))
    safe_size = max(int(size_bytes or 0), 0)
    target_required_bytes = int(safe_size * multiplier)
    staging_required_bytes = int(safe_size * staging_multiplier)

    def _usage_for_path(p: Path) -> Optional[int]:
        probe = p
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        if not probe.exists():
            return None
        try:
            return int(shutil.disk_usage(str(probe)).free)
        except OSError:
            return None

    target_free = _usage_for_path(file_path.parent)
    staging_free = _usage_for_path(cfg.staging_root)

    if always_staging:
        use_staging = True
        required_bytes = staging_required_bytes
        sufficient = staging_free is not None and staging_free >= staging_required_bytes
        if sufficient:
            reason = (
                f"ALWAYS_USE_STAGING=true: routing temp remux and .orig backup to "
                f"{cfg.staging_root.as_posix()} ({staging_free / (1024**3):.2f} GB free >= "
                f"{staging_required_bytes / (1024**3):.2f} GB required at {staging_multiplier:.2f}x)."
            )
        else:
            avail_str = f"{staging_free / (1024**3):.2f} GB" if staging_free is not None else "unavailable"
            reason = (
                f"INSUFFICIENT_DISK_SPACE: {cfg.staging_root.as_posix()} has {avail_str} free, "
                f"below required {staging_required_bytes / (1024**3):.2f} GB "
                f"({staging_multiplier:.2f}x source size)."
            )
    elif target_free is not None and target_free >= target_required_bytes:
        use_staging = False
        required_bytes = target_required_bytes
        sufficient = True
        reason = (
            f"Target drive has {target_free / (1024**3):.2f} GB free "
            f"(>= {target_required_bytes / (1024**3):.2f} GB required at {multiplier:.2f}x)."
        )
    else:
        use_staging = True
        required_bytes = staging_required_bytes
        sufficient = staging_free is not None and staging_free >= staging_required_bytes
        if sufficient:
            t_str = f"{target_free / (1024**3):.2f} GB" if target_free is not None else "unavailable"
            reason = (
                f"Target drive free space ({t_str}) is below {multiplier:.2f}x source "
                f"({target_required_bytes / (1024**3):.2f} GB); routing temp remux and .orig backup "
                f"to {cfg.staging_root.as_posix()} ({staging_free / (1024**3):.2f} GB free >= "
                f"{staging_required_bytes / (1024**3):.2f} GB required)."
            )
        else:
            avail_str = f"{staging_free / (1024**3):.2f} GB" if staging_free is not None else "unavailable"
            reason = (
                f"INSUFFICIENT_DISK_SPACE: target drive below {multiplier:.2f}x and "
                f"{cfg.staging_root.as_posix()} has {avail_str} free (< "
                f"{staging_required_bytes / (1024**3):.2f} GB required at {staging_multiplier:.2f}x)."
            )

    return {
        "source_size_bytes": safe_size,
        "source_size_gb": round(safe_size / (1024**3), 3),
        "required_free_bytes": required_bytes,
        "required_free_gb": round(required_bytes / (1024**3), 3),
        "target_required_bytes": target_required_bytes,
        "staging_required_bytes": staging_required_bytes,
        "staging_required_gb": round(staging_required_bytes / (1024**3), 3),
        "multiplier": multiplier,
        "staging_multiplier": staging_multiplier,
        "always_use_staging": always_staging,
        "target_free_bytes": target_free,
        "staging_free_bytes": staging_free,
        "target_free_gb": round(target_free / (1024**3), 2) if target_free is not None else None,
        "staging_free_gb": round(staging_free / (1024**3), 2) if staging_free is not None else None,
        "staging_root": cfg.staging_root.as_posix(),
        "use_staging_swap": use_staging,
        "sufficient_space": sufficient,
        "error_code": None if sufficient else "INSUFFICIENT_DISK_SPACE",
        "reason": reason,
    }


def evaluate_video_and_build_plan(
    *,
    file_path: Path,
    size_bytes: int,
    overall_bitrate: Optional[int],
    streams: Sequence[dict[str, Any]],
    origin: OriginClassification,
    settings: Optional[RuntimeSettings] = None,
    keep_lossless: Optional[bool] = None,
    foreign_default_audio: Optional[str] = None,
) -> dict[str, Any]:
    """
    Evaluate Roku Direct Play compatibility, apply Auto Foreign-Film Protection Policy,
    emit structured audit findings, and generate an exact Before/After stream plan.
    """
    cfg = settings or get_settings()
    use_keep_lossless = cfg.keep_lossless_audio_default if keep_lossless is None else bool(keep_lossless)
    default_audio_pref = (foreign_default_audio or cfg.foreign_default_audio or "original").strip().lower()
    if default_audio_pref not in {"original", "english"}:
        default_audio_pref = "original"

    findings: list[dict[str, Any]] = []
    video_streams = [s for s in streams if s.get("codec_type") == "video"]
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
    subtitle_streams = [s for s in streams if s.get("codec_type") == "subtitle"]

    needs_remux = False
    video_transcode_needed = False

    # ------------------------------------------------------------------
    # 1. Video Stream Evaluation (Lossless-First -c:v copy)
    # ------------------------------------------------------------------
    primary_video: Optional[dict[str, Any]] = None
    extra_video_streams: list[dict[str, Any]] = []
    for vs in video_streams:
        if _is_cover_art_stream(vs):
            extra_video_streams.append(vs)
        elif primary_video is None:
            primary_video = vs
        else:
            extra_video_streams.append(vs)

    planned_video: list[dict[str, Any]] = []
    stripped_streams: list[dict[str, Any]] = []

    if primary_video is not None:
        is_native, blocker_code, blocker_summary = _check_video_stream_roku_compat(primary_video)
        if is_native:
            planned_video.append(
                {
                    "action": "COPY",
                    "source_stream_index": int(primary_video["stream_index"]),
                    "codec_name": primary_video["codec_name"],
                    "profile": primary_video.get("profile"),
                    "pix_fmt": primary_video.get("pix_fmt"),
                    "width": primary_video.get("width"),
                    "height": primary_video.get("height"),
                    "color_transfer": primary_video.get("color_transfer"),
                    "ffmpeg_video_flag": "-c:v copy",
                    "disposition": "default",
                    "reason": "Roku-native video stream preserved untouched with zero quality loss",
                }
            )
            if primary_video.get("is_forced") or not primary_video.get("is_default"):
                needs_remux = True
                findings.append(
                    {
                        "code": "VIDEO_DISPOSITION_NORMALIZE",
                        "severity": "LOW",
                        "summary": f"Primary video stream #{primary_video['stream_index']} has non-standard disposition (forced={bool(primary_video.get('is_forced'))}, default={bool(primary_video.get('is_default'))}).",
                        "recommended_action": "Normalize with -disposition:v:0 default.",
                    }
                )
        else:
            video_transcode_needed = True
            findings.append(
                {
                    "code": blocker_code or "VIDEO_CODEC_INCOMPATIBLE",
                    "severity": "HIGH",
                    "summary": blocker_summary or "Primary video codec is incompatible with Roku Direct Play.",
                    "recommended_action": "Explicit user opt-in required to transcode video to H.264/HEVC in Pass 5.",
                }
            )
            planned_video.append(
                {
                    "action": "TRANSCODE_OPT_IN_REQUIRED",
                    "source_stream_index": int(primary_video["stream_index"]),
                    "codec_name": primary_video["codec_name"],
                    "profile": primary_video.get("profile"),
                    "pix_fmt": primary_video.get("pix_fmt"),
                    "width": primary_video.get("width"),
                    "height": primary_video.get("height"),
                    "color_transfer": primary_video.get("color_transfer"),
                    "ffmpeg_video_flag": "USER_OPT_IN_REQUIRED",
                    "disposition": "default",
                    "reason": blocker_summary or "Requires explicit user opt-in video transcode",
                }
            )

    for extra_v in extra_video_streams:
        is_cover = _is_cover_art_stream(extra_v)
        if not is_cover:
            needs_remux = True
        findings.append(
            {
                "code": "COVER_ART_VIDEO_STREAM" if is_cover else "EXTRA_VIDEO_STREAM",
                "severity": "LOW" if is_cover else "MEDIUM",
                "summary": (
                    f"Embedded cover-art stream #{extra_v['stream_index']} ({extra_v['codec_name']}) "
                    "can break Roku Direct Play detection."
                )
                if is_cover
                else f"Extra video stream #{extra_v['stream_index']} ({extra_v['codec_name']}) should be stripped.",
                "recommended_action": "Strip via -map 0:v:0 and normalize -disposition:v:0 default.",
            }
        )
        stripped_streams.append(
            {
                "stream_index": int(extra_v["stream_index"]),
                "codec_type": "video",
                "codec_name": extra_v["codec_name"],
                "language": None,
                "reason": "embedded_cover_art_stream" if is_cover else "extra_video_stream",
            }
        )

    # Non-blocking High Bitrate Ethernet Warning (> 75 Mbps)
    if overall_bitrate and overall_bitrate > HIGH_BITRATE_WARN_BPS:
        mbps = overall_bitrate / 1_000_000
        findings.append(
            {
                "code": "HIGH_BITRATE_ETHERNET_WARN",
                "severity": "LOW",
                "summary": (
                    f"Overall bitrate is {mbps:.1f} Mbps (> 75 Mbps). "
                    "5 GHz Wi-Fi is recommended over 100 Mbps Roku Ethernet (non-blocking)."
                ),
                "recommended_action": "Use 5 GHz Wi-Fi on Roku for high-bitrate UHD remux playback.",
            }
        )

    # ------------------------------------------------------------------
    # 2. Audio Stream Evaluation & Auto Foreign-Film Protection Policy
    # ------------------------------------------------------------------
    planned_audio: list[dict[str, Any]] = []
    non_commentary_audio = [s for s in audio_streams if not s.get("is_commentary")]
    commentary_audio = [s for s in audio_streams if s.get("is_commentary")]

    if origin.review_required:
        findings.append(
            {
                "code": "ORIGIN_REVIEW_REQUIRED",
                "severity": "HIGH",
                "summary": (
                    f"Origin language uncertain (lang={origin.origin_lang}, confidence={origin.origin_confidence:.2f}, "
                    f"source={origin.origin_source}). Auto-strip LOCKED until origin is confirmed."
                ),
                "recommended_action": "Confirm origin language via PATCH /api/video/{id}/origin to unlock stream planning.",
            }
        )
        # Fail-safe lock: preserve ALL non-commentary tracks untouched
        for idx_a, s in enumerate(non_commentary_audio):
            planned_audio.append(
                {
                    "role": "protected_review_lock",
                    "action": "KEEP_PROTECTED",
                    "source_stream_index": int(s["stream_index"]),
                    "source_codec": s["codec_name"],
                    "target_codec": s["codec_name"],
                    "target_channels": _safe_int(s.get("channels")) or 2,
                    "target_bitrate": s.get("bitrate"),
                    "language": normalize_language_code(s.get("language")),
                    "title": s.get("title") or f"{language_display_name(s.get('language'))} (Locked)",
                    "protected_origin": True,
                    "is_default": bool(s.get("is_default")) or idx_a == 0,
                    "reason": "Fail-safe REVIEW_REQUIRED lock preserves all non-commentary audio tracks",
                }
            )
    elif origin.is_foreign_film:
        orig_lang = origin.origin_lang
        findings.append(
            {
                "code": "FOREIGN_ORIGIN_PROTECTED",
                "severity": "LOW",
                "summary": (
                    f"Foreign-origin title detected ({language_display_name(orig_lang)} [{orig_lang}], "
                    f"confidence={origin.origin_confidence:.2f} via {origin.origin_source}). "
                    "Original-language audio is locked KEEP alongside English dub (if present) and English subtitles."
                ),
                "recommended_action": "Preserve Original-Language 5.1 + 2.0 and English Dub 5.1 + 2.0 + English SRTs.",
            }
        )
        orig_tracks = [
            s for s in non_commentary_audio if normalize_language_code(s.get("language")) == orig_lang
        ]
        eng_tracks = [
            s for s in non_commentary_audio if normalize_language_code(s.get("language")) == "eng"
        ]
        other_tracks = [
            s
            for s in non_commentary_audio
            if normalize_language_code(s.get("language")) not in {orig_lang, "eng"}
        ]

        orig_plan, orig_kept, orig_findings, orig_remux = _plan_language_audio_pair(
            orig_lang,
            orig_tracks,
            is_protected_origin=True,
            keep_lossless=use_keep_lossless,
        )
        eng_plan, eng_kept, eng_findings, eng_remux = _plan_language_audio_pair(
            "eng",
            eng_tracks,
            is_protected_origin=False,
            keep_lossless=False,
        )

        findings.extend(orig_findings)
        findings.extend(eng_findings)
        needs_remux = needs_remux or orig_remux or eng_remux

        if default_audio_pref == "english" and eng_plan:
            eng_plan[0]["is_default"] = True
            planned_audio.extend(eng_plan)
            planned_audio.extend(orig_plan)
        else:
            if orig_plan:
                orig_plan[0]["is_default"] = True
            elif eng_plan:
                eng_plan[0]["is_default"] = True
            planned_audio.extend(orig_plan)
            planned_audio.extend(eng_plan)

        kept_indices = orig_kept | eng_kept
        for s in orig_tracks + eng_tracks:
            if int(s["stream_index"]) not in kept_indices:
                stripped_streams.append(
                    {
                        "stream_index": int(s["stream_index"]),
                        "codec_type": "audio",
                        "codec_name": s["codec_name"],
                        "language": normalize_language_code(s.get("language")),
                        "reason": "replaced_by_roku_ac3_aac_pair",
                    }
                )
        for s in other_tracks:
            needs_remux = True
            stripped_streams.append(
                {
                    "stream_index": int(s["stream_index"]),
                    "codec_type": "audio",
                    "codec_name": s["codec_name"],
                    "language": normalize_language_code(s.get("language")),
                    "reason": "non_origin_third_language_dub",
                }
            )
    else:
        # English-origin (confidence >= 0.80)
        eng_tracks = [
            s for s in non_commentary_audio if normalize_language_code(s.get("language")) == "eng"
        ]
        foreign_dubs = [
            s for s in non_commentary_audio if normalize_language_code(s.get("language")) != "eng"
        ]

        eng_plan, eng_kept, eng_findings, eng_remux = _plan_language_audio_pair(
            "eng",
            eng_tracks,
            is_protected_origin=True,
            keep_lossless=use_keep_lossless,
        )
        findings.extend(eng_findings)
        needs_remux = needs_remux or eng_remux
        if eng_plan:
            eng_plan[0]["is_default"] = True
        planned_audio.extend(eng_plan)

        for s in eng_tracks:
            if int(s["stream_index"]) not in eng_kept:
                stripped_streams.append(
                    {
                        "stream_index": int(s["stream_index"]),
                        "codec_type": "audio",
                        "codec_name": s["codec_name"],
                        "language": "eng",
                        "reason": "lossless_or_redundant_replaced_by_ac3_aac",
                    }
                )
        for s in foreign_dubs:
            needs_remux = True
            stripped_streams.append(
                {
                    "stream_index": int(s["stream_index"]),
                    "codec_type": "audio",
                    "codec_name": s["codec_name"],
                    "language": normalize_language_code(s.get("language")),
                    "reason": "non_origin_foreign_dub",
                }
            )
        if foreign_dubs:
            findings.append(
                {
                    "code": "AUDIO_FOREIGN_DUB_BLOAT",
                    "severity": "LOW",
                    "summary": f"{len(foreign_dubs)} non-English dub track(s) on an English-origin title can be stripped.",
                    "recommended_action": "Strip foreign dubs while keeping English 5.1 + English 2.0.",
                }
            )

    if not origin.review_required:
        for comm in commentary_audio:
            needs_remux = True
            stripped_streams.append(
                {
                    "stream_index": int(comm["stream_index"]),
                    "codec_type": "audio",
                    "codec_name": comm["codec_name"],
                    "language": normalize_language_code(comm.get("language")),
                    "reason": "commentary_track",
                }
            )

    # Check if default audio stream in source is incompatible (e.g. DTS/TrueHD set as default)
    default_audio_sources = [s for s in non_commentary_audio if s.get("is_default")]
    if default_audio_sources:
        def_codec = str(default_audio_sources[0].get("codec_name") or "").lower()
        if def_codec not in ROKU_NATIVE_AUDIO_CODECS and not any(
            f["code"] == "AUDIO_INCOMPATIBLE_CODEC" for f in findings
        ):
            needs_remux = True
            findings.append(
                {
                    "code": "AUDIO_DEFAULT_INCOMPATIBLE",
                    "severity": "HIGH",
                    "summary": (
                        f"Default audio stream #{default_audio_sources[0]['stream_index']} uses "
                        f"'{def_codec}' which triggers Roku audio transcoding."
                    ),
                    "recommended_action": "Set Roku-native AC3/EAC3 5.1 (or AAC 2.0) as default audio stream.",
                }
            )

    # ------------------------------------------------------------------
    # 3. Subtitle Stream Evaluation
    # ------------------------------------------------------------------
    planned_subtitles: list[dict[str, Any]] = []
    eng_text_subs: list[dict[str, Any]] = []
    eng_bitmap_subs: list[dict[str, Any]] = []
    stripped_sub_count = 0

    for sub in subtitle_streams:
        sub_lang = normalize_language_code(sub.get("language"))
        sub_codec = str(sub.get("codec_name") or "").lower()
        is_text = sub_codec in ROKU_NATIVE_SUBTITLE_CODECS
        is_bitmap_or_blocker = sub_codec in BITMAP_OR_BLOCKER_SUBTITLE_CODECS

        if sub_lang == "eng":
            if is_text:
                eng_text_subs.append(sub)
            else:
                eng_bitmap_subs.append(sub)

        keep_sub = False
        if origin.review_required:
            keep_sub = is_text and sub_lang in {"eng", "und"}
        else:
            keep_sub = is_text and sub_lang == "eng"

        if keep_sub:
            sub_kind = (
                "Forced"
                if sub.get("is_forced")
                else ("SDH" if sub.get("is_hearing_impaired") else "Standard")
            )
            planned_subtitles.append(
                {
                    "action": "COPY",
                    "source_stream_index": int(sub["stream_index"]),
                    "codec_name": sub_codec,
                    "language": sub_lang,
                    "kind": sub_kind,
                    "is_forced": bool(sub.get("is_forced")),
                    "is_hearing_impaired": bool(sub.get("is_hearing_impaired")),
                    "title": sub.get("title") or f"{language_display_name(sub_lang)} ({sub_kind} SRT)",
                    "reason": "Roku-native English text subtitle preserved",
                }
            )
        else:
            stripped_sub_count += 1
            # Extra/foreign subtitles are stripped when remuxing, but do not force a Direct-Play-ready file to remux.
            stripped_streams.append(
                {
                    "stream_index": int(sub["stream_index"]),
                    "codec_type": "subtitle",
                    "codec_name": sub_codec,
                    "language": sub_lang,
                    "reason": "bitmap_or_ass_subtitle" if is_bitmap_or_blocker else "non_english_subtitle",
                }
            )

    if eng_bitmap_subs and not eng_text_subs:
        findings.append(
            {
                "code": "SUBTITLE_PGS_ONLY_ENGLISH",
                "severity": "MEDIUM",
                "summary": (
                    f"English subtitles exist only as bitmap/non-SRT ({eng_bitmap_subs[0]['codec_name']}); "
                    "Roku cannot Direct Play PGS/VOBSUB without burn-in."
                ),
                "recommended_action": "Obtain or extract an external English SRT subtitle alongside remux.",
            }
        )
    elif stripped_sub_count > 0 and not origin.review_required:
        findings.append(
            {
                "code": "SUBTITLE_BLOAT_STRIPPABLE",
                "severity": "LOW",
                "summary": f"{stripped_sub_count} foreign or bitmap (PGS/VOBSUB/ASS) subtitle stream(s) scheduled for removal.",
                "recommended_action": "Keep English SRT/SDH/Forced subtitles and strip subtitle bloat.",
            }
        )

    # ------------------------------------------------------------------
    # 4. Final Roku Status Classification
    # ------------------------------------------------------------------
    if origin.review_required:
        roku_status = "REVIEW_REQUIRED"
    elif video_transcode_needed:
        roku_status = "VIDEO_TRANSCODE_NEEDED"
    elif needs_remux:
        roku_status = "REMUX_AUDIO_ONLY"
    else:
        roku_status = "DIRECT_PLAY_READY"

    disk_preflight = compute_disk_preflight(file_path, size_bytes, settings=cfg)

    auto_remux_eligible = (
        roku_status == "REMUX_AUDIO_ONLY"
        and origin.origin_confidence >= 0.95
        and not origin.review_required
        and not video_transcode_needed
    )

    return {
        "roku_status": roku_status,
        "video_transcode_needed": video_transcode_needed,
        "auto_remux_eligible": auto_remux_eligible,
        "keep_lossless": use_keep_lossless,
        "foreign_default_audio": default_audio_pref,
        "origin": {
            "origin_lang": origin.origin_lang,
            "origin_lang_name": language_display_name(origin.origin_lang),
            "origin_confidence": origin.origin_confidence,
            "origin_source": origin.origin_source,
            "is_foreign_film": origin.is_foreign_film,
            "review_required": origin.review_required,
            "reasons": list(origin.reasons),
        },
        "before_streams": list(streams),
        "after_plan": {
            "video": planned_video,
            "audio": planned_audio,
            "subtitles": planned_subtitles,
            "stripped": stripped_streams,
        },
        "findings": findings,
        "disk_preflight": disk_preflight,
    }


def _load_streams_for_file(conn: sqlite3.Connection, video_file_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, stream_index, COALESCE(codec_type, stream_type) AS codec_type,
               codec_name, profile, pix_fmt, width, height, level,
               color_transfer, color_primaries, channels, channel_layout,
               bitrate, language, title, is_default, is_forced,
               is_hearing_impaired, is_commentary, disposition_json, side_data_json
        FROM video_streams
        WHERE video_file_id = ?
        ORDER BY stream_index ASC
        """,
        (video_file_id,),
    ).fetchall()
    result: list[dict[str, Any]] = []
    for r in rows:
        try:
            disp = json.loads(r["disposition_json"] or "{}")
        except json.JSONDecodeError:
            disp = {}
        try:
            side_data = json.loads(r["side_data_json"] or "[]")
        except json.JSONDecodeError:
            side_data = []
        result.append(
            {
                "id": int(r["id"]),
                "stream_index": int(r["stream_index"]),
                "codec_type": str(r["codec_type"] or ""),
                "codec_name": str(r["codec_name"] or ""),
                "profile": r["profile"],
                "pix_fmt": r["pix_fmt"],
                "width": r["width"],
                "height": r["height"],
                "level": r["level"],
                "color_transfer": r["color_transfer"],
                "color_primaries": r["color_primaries"],
                "channels": r["channels"],
                "channel_layout": r["channel_layout"],
                "bitrate": r["bitrate"],
                "language": r["language"],
                "title": r["title"],
                "is_default": bool(r["is_default"]),
                "is_forced": bool(r["is_forced"]),
                "is_hearing_impaired": bool(r["is_hearing_impaired"]),
                "is_commentary": bool(r["is_commentary"]),
                "disposition": disp,
                "side_data": side_data,
            }
        )
    return result


def _load_findings_for_files(
    conn: sqlite3.Connection,
    file_ids: Sequence[int],
) -> dict[int, list[dict[str, Any]]]:
    by_file: dict[int, list[dict[str, Any]]] = {int(fid): [] for fid in file_ids}
    for batch in chunk_ids(file_ids):
        placeholders = ",".join("?" for _ in batch)
        rows = conn.execute(
            f"""
            SELECT id, video_file_id, COALESCE(code, finding_type) AS code,
                   severity, summary, recommended_action, status, created_at
            FROM video_audit_findings
            WHERE video_file_id IN ({placeholders})
            ORDER BY id ASC
            """,
            batch,
        ).fetchall()
        for r in rows:
            by_file[int(r["video_file_id"])].append(
                {
                    "id": int(r["id"]),
                    "code": str(r["code"] or ""),
                    "severity": str(r["severity"] or "LOW"),
                    "summary": str(r["summary"] or ""),
                    "recommended_action": r["recommended_action"] or "",
                    "status": str(r["status"] or "open"),
                    "created_at": str(r["created_at"] or ""),
                }
            )
    return by_file


def _load_streams_for_files(
    conn: sqlite3.Connection,
    file_ids: Sequence[int],
) -> dict[int, list[dict[str, Any]]]:
    by_file: dict[int, list[dict[str, Any]]] = {int(fid): [] for fid in file_ids}
    for batch in chunk_ids(file_ids):
        placeholders = ",".join("?" for _ in batch)
        rows = conn.execute(
            f"""
            SELECT id, video_file_id, stream_index, COALESCE(codec_type, stream_type) AS codec_type,
                   codec_name, profile, pix_fmt, width, height, level,
                   color_transfer, color_primaries, channels, channel_layout,
                   bitrate, language, title, is_default, is_forced,
                   is_hearing_impaired, is_commentary, disposition_json, side_data_json
            FROM video_streams
            WHERE video_file_id IN ({placeholders})
            ORDER BY video_file_id ASC, stream_index ASC
            """,
            batch,
        ).fetchall()
        for r in rows:
            try:
                disp = json.loads(r["disposition_json"] or "{}")
            except json.JSONDecodeError:
                disp = {}
            try:
                side_data = json.loads(r["side_data_json"] or "[]")
            except json.JSONDecodeError:
                side_data = []
            by_file[int(r["video_file_id"])].append(
                {
                    "id": int(r["id"]),
                    "stream_index": int(r["stream_index"]),
                    "codec_type": str(r["codec_type"] or ""),
                    "codec_name": str(r["codec_name"] or ""),
                    "profile": r["profile"],
                    "pix_fmt": r["pix_fmt"],
                    "width": r["width"],
                    "height": r["height"],
                    "level": r["level"],
                    "color_transfer": r["color_transfer"],
                    "color_primaries": r["color_primaries"],
                    "channels": r["channels"],
                    "channel_layout": r["channel_layout"],
                    "bitrate": r["bitrate"],
                    "language": r["language"],
                    "title": r["title"],
                    "is_default": bool(r["is_default"]),
                    "is_forced": bool(r["is_forced"]),
                    "is_hearing_impaired": bool(r["is_hearing_impaired"]),
                    "is_commentary": bool(r["is_commentary"]),
                    "disposition": disp,
                    "side_data": side_data,
                }
            )
    return by_file


def _row_to_video_record(
    row: sqlite3.Row,
    streams: list[dict[str, Any]],
    findings: list[dict[str, Any]],
) -> dict[str, Any]:
    try:
        reasons = json.loads(row["origin_reasons_json"] or "[]")
    except (json.JSONDecodeError, KeyError):
        reasons = []
    origin_lang = str(row["origin_lang"] or "und")
    arr_linked = bool(row["radarr_movie_id"] is not None or row["sonarr_series_id"] is not None)
    return {
        "id": int(row["id"]),
        "file_path": str(row["file_path"] or row["path"]),
        "rel_path": str(row["rel_path"] or ""),
        "library_type": str(row["library_type"]),
        "title": row["title"] or Path(str(row["file_path"] or row["path"])).stem,
        "year": row["year"],
        "size_bytes": int(row["size_bytes"] or row["file_size"] or 0),
        "duration_sec": row["duration_sec"],
        "container": row["container"],
        "video_codec": row["video_codec"],
        "overall_bitrate": row["overall_bitrate"],
        "radarr_movie_id": row["radarr_movie_id"],
        "sonarr_series_id": row["sonarr_series_id"],
        "sonarr_episode_file_id": row["sonarr_episode_file_id"],
        "tmdb_id": row["tmdb_id"],
        "tvdb_id": row["tvdb_id"],
        "arr_linked": arr_linked,
        "arr_original_language": row["arr_original_language"],
        "arr_original_title": row["arr_original_title"],
        "origin_lang": origin_lang,
        "origin_lang_name": language_display_name(origin_lang),
        "origin_confidence": float(row["origin_confidence"] or 0.0),
        "origin_source": row["origin_source"] or "stream_heuristic",
        "origin_reasons": reasons,
        "is_foreign_film": bool(row["is_foreign_film"]),
        "review_required": bool(row["review_required"]),
        "roku_status": str(row["roku_status"] or "REVIEW_REQUIRED"),
        "last_probed_at": row["last_probed_at"] or row["inspected_at"],
        "probe_error": row["probe_error"],
        "streams": streams,
        "findings": findings,
    }


def inspect_and_upsert_video_file(
    file_path: Path,
    *,
    library_type: str,
    library_root: Path,
    db_path: Optional[Path] = None,
    settings: Optional[RuntimeSettings] = None,
    arr_metadata: Optional[dict[str, Any]] = None,
    probe_fn: Optional[ProbeFn] = None,
    probe_payload: Optional[dict[str, Any]] = None,
    force_reprobe: bool = False,
) -> dict[str, Any]:
    """
    Probe (using mtime_ns + size_bytes cache), classify origin, evaluate Roku compatibility,
    and persist video_files + video_streams + video_audit_findings atomically in SQLite WAL.
    """
    cfg = settings or get_settings()
    target_db = db_path or get_db_path()
    init_db(target_db)

    abs_path = file_path.resolve() if file_path.exists() else file_path
    path_str = abs_path.as_posix()
    try:
        rel_path = abs_path.relative_to(library_root.resolve() if library_root.exists() else library_root).as_posix()
    except ValueError:
        rel_path = abs_path.name

    stat_size = 0
    stat_mtime_ns = 0
    if abs_path.is_file():
        try:
            st = abs_path.stat()
            stat_size = int(st.st_size)
            stat_mtime_ns = int(st.st_mtime_ns)
        except OSError:
            pass

    now_iso = _utc_now_iso()

    with db_write_session(target_db) as conn:
        existing = conn.execute(
            "SELECT * FROM video_files WHERE file_path = ? OR path = ? LIMIT 1",
            (path_str, path_str),
        ).fetchone()

        # Merge existing + incoming Arr metadata
        merged_arr: dict[str, Any] = {
            "radarr_movie_id": existing["radarr_movie_id"] if existing else None,
            "sonarr_series_id": existing["sonarr_series_id"] if existing else None,
            "sonarr_episode_file_id": existing["sonarr_episode_file_id"] if existing else None,
            "tmdb_id": existing["tmdb_id"] if existing else None,
            "tvdb_id": existing["tvdb_id"] if existing else None,
            "arr_original_language": existing["arr_original_language"] if existing else None,
            "arr_original_title": existing["arr_original_title"] if existing else None,
            "arr_source": None,
            "title": existing["title"] if existing else None,
            "year": existing["year"] if existing else None,
        }
        if existing:
            if existing["radarr_movie_id"] is not None:
                merged_arr["arr_source"] = "radarr"
            elif existing["sonarr_series_id"] is not None:
                merged_arr["arr_source"] = "sonarr"

        if arr_metadata:
            for key in (
                "radarr_movie_id",
                "sonarr_series_id",
                "sonarr_episode_file_id",
                "tmdb_id",
                "tvdb_id",
                "arr_original_language",
                "arr_original_title",
                "arr_source",
                "title",
                "year",
            ):
                if arr_metadata.get(key) is not None:
                    merged_arr[key] = arr_metadata[key]

        inferred_title, inferred_year = infer_title_and_year(abs_path, library_type)
        final_title = str(merged_arr["title"] or inferred_title)
        final_year = merged_arr["year"] if merged_arr["year"] is not None else inferred_year

        # Preserve manual user_override if already set
        user_override_lang: Optional[str] = None
        if existing and existing["origin_source"] == "user_override" and existing["origin_lang"]:
            user_override_lang = str(existing["origin_lang"])

        # Decide whether we can reuse cached ffprobe streams
        cache_hit = (
            not force_reprobe
            and probe_payload is None
            and existing is not None
            and stat_mtime_ns > 0
            and int(existing["mtime_ns"] or 0) == stat_mtime_ns
            and (
                int(existing["file_size"] or 0) == stat_size
                or int(existing["size_bytes"] or 0) == stat_size
            )
            and existing["last_probed_at"] is not None
            and not existing["probe_error"]
        )

        probe_error: Optional[str] = None
        parsed_streams: list[dict[str, Any]] = []
        file_meta: dict[str, Any] = {
            "size_bytes": stat_size or (int(existing["size_bytes"] or 0) if existing else 0),
            "duration_sec": existing["duration_sec"] if existing else None,
            "container": existing["container"] if existing else abs_path.suffix.lstrip(".").lower(),
            "overall_bitrate": existing["overall_bitrate"] if existing else None,
            "video_codec": existing["video_codec"] if existing else None,
        }

        if cache_hit and existing is not None:
            parsed_streams = _load_streams_for_file(conn, int(existing["id"]))
        else:
            raw_probe: Optional[dict[str, Any]] = probe_payload
            if raw_probe is None:
                try:
                    prober = probe_fn or run_ffprobe
                    raw_probe = prober(abs_path)
                except Exception as exc:
                    probe_error = str(exc)
            if raw_probe is not None:
                file_meta, parsed_streams = parse_ffprobe_payload(
                    raw_probe,
                    file_path=abs_path,
                    fallback_size_bytes=stat_size,
                )

        # Local .nfo fallback when no Arr language or manual override is present
        nfo_meta = None
        if not user_override_lang and not merged_arr["arr_original_language"] and abs_path.parent.exists():
            nfo_meta = read_nfo_metadata(abs_path)
            if nfo_meta:
                if merged_arr["tmdb_id"] is None and nfo_meta.tmdb_id is not None:
                    merged_arr["tmdb_id"] = nfo_meta.tmdb_id
                if merged_arr["tvdb_id"] is None and nfo_meta.tvdb_id is not None:
                    merged_arr["tvdb_id"] = nfo_meta.tvdb_id

        audio_streams = [s for s in parsed_streams if s.get("codec_type") == "audio"]
        origin = classify_video_origin(
            file_path=abs_path,
            audio_streams=audio_streams,
            arr_original_language=merged_arr["arr_original_language"],
            arr_source=merged_arr["arr_source"],
            nfo_metadata=nfo_meta,
            user_override_lang=user_override_lang,
        )

        plan = evaluate_video_and_build_plan(
            file_path=abs_path,
            size_bytes=int(file_meta["size_bytes"] or 0),
            overall_bitrate=file_meta["overall_bitrate"],
            streams=parsed_streams,
            origin=origin,
            settings=cfg,
            foreign_default_audio=(existing["user_default_audio"] if existing else None),
        )

        roku_status = plan["roku_status"]
        findings = list(plan["findings"])
        if probe_error:
            roku_status = "REVIEW_REQUIRED"
            findings.append(
                {
                    "code": "FFPROBE_ERROR",
                    "severity": "HIGH",
                    "summary": f"Failed to probe video streams: {probe_error}",
                    "recommended_action": "Verify file permissions and media container integrity.",
                }
            )

        arr_synced_at = now_iso if arr_metadata else (existing["arr_synced_at"] if existing else None)
        last_probed_at = (
            existing["last_probed_at"]
            if (cache_hit and existing and existing["last_probed_at"])
            else now_iso
        )

        if existing is None:
            cursor = conn.execute(
                """
                INSERT INTO video_files (
                    library_type, path, file_path, rel_path, title, year,
                    file_size, size_bytes, mtime_ns, duration_sec, container,
                    video_codec, overall_bitrate, roku_status,
                    origin_lang, origin_confidence, origin_source,
                    is_foreign_film, review_required, origin_reasons_json,
                    radarr_movie_id, sonarr_series_id, sonarr_episode_file_id,
                    tmdb_id, tvdb_id, arr_original_language, arr_original_title,
                    arr_synced_at, inspected_at, last_probed_at, probe_error, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, ?, ?
                )
                """,
                (
                    library_type,
                    path_str,
                    path_str,
                    rel_path,
                    final_title,
                    final_year,
                    stat_size if stat_size > 0 else int(file_meta["size_bytes"] or 0),
                    int(file_meta["size_bytes"] or 0),
                    stat_mtime_ns,
                    file_meta["duration_sec"],
                    file_meta["container"],
                    file_meta["video_codec"],
                    file_meta["overall_bitrate"],
                    roku_status,
                    origin.origin_lang,
                    origin.origin_confidence,
                    origin.origin_source,
                    1 if origin.is_foreign_film else 0,
                    1 if origin.review_required else 0,
                    json.dumps(list(origin.reasons)),
                    merged_arr["radarr_movie_id"],
                    merged_arr["sonarr_series_id"],
                    merged_arr["sonarr_episode_file_id"],
                    merged_arr["tmdb_id"],
                    merged_arr["tvdb_id"],
                    merged_arr["arr_original_language"],
                    merged_arr["arr_original_title"],
                    arr_synced_at,
                    last_probed_at,
                    last_probed_at,
                    probe_error,
                    now_iso,
                ),
            )
            video_file_id = int(cursor.lastrowid)
        else:
            video_file_id = int(existing["id"])
            conn.execute(
                """
                UPDATE video_files
                SET library_type = ?, path = ?, file_path = ?, rel_path = ?, title = ?, year = ?,
                    file_size = ?, size_bytes = ?, mtime_ns = ?, duration_sec = ?, container = ?,
                    video_codec = ?, overall_bitrate = ?, roku_status = ?,
                    origin_lang = ?, origin_confidence = ?, origin_source = ?,
                    is_foreign_film = ?, review_required = ?, origin_reasons_json = ?,
                    radarr_movie_id = ?, sonarr_series_id = ?, sonarr_episode_file_id = ?,
                    tmdb_id = ?, tvdb_id = ?, arr_original_language = ?, arr_original_title = ?,
                    arr_synced_at = ?, inspected_at = ?, last_probed_at = ?, probe_error = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    library_type,
                    path_str,
                    path_str,
                    rel_path,
                    final_title,
                    final_year,
                    stat_size if stat_size > 0 else int(file_meta["size_bytes"] or 0),
                    int(file_meta["size_bytes"] or 0),
                    stat_mtime_ns,
                    file_meta["duration_sec"],
                    file_meta["container"],
                    file_meta["video_codec"],
                    file_meta["overall_bitrate"],
                    roku_status,
                    origin.origin_lang,
                    origin.origin_confidence,
                    origin.origin_source,
                    1 if origin.is_foreign_film else 0,
                    1 if origin.review_required else 0,
                    json.dumps(list(origin.reasons)),
                    merged_arr["radarr_movie_id"],
                    merged_arr["sonarr_series_id"],
                    merged_arr["sonarr_episode_file_id"],
                    merged_arr["tmdb_id"],
                    merged_arr["tvdb_id"],
                    merged_arr["arr_original_language"],
                    merged_arr["arr_original_title"],
                    arr_synced_at,
                    last_probed_at,
                    last_probed_at,
                    probe_error,
                    now_iso,
                    video_file_id,
                ),
            )

        # Replace streams when freshly probed (not cache hit)
        if not cache_hit:
            conn.execute("DELETE FROM video_streams WHERE video_file_id = ?", (video_file_id,))
            for s in parsed_streams:
                conn.execute(
                    """
                    INSERT INTO video_streams (
                        video_file_id, stream_index, stream_type, codec_type, codec_name,
                        profile, channels, channel_layout, language, title,
                        is_default, is_forced, is_hearing_impaired, is_commentary,
                        bitrate, width, height, level, color_transfer, color_primaries,
                        pix_fmt, disposition_json, side_data_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        video_file_id,
                        int(s["stream_index"]),
                        s["codec_type"],
                        s["codec_type"],
                        s["codec_name"],
                        s.get("profile"),
                        s.get("channels"),
                        s.get("channel_layout"),
                        s.get("language"),
                        s.get("title"),
                        1 if s.get("is_default") else 0,
                        1 if s.get("is_forced") else 0,
                        1 if s.get("is_hearing_impaired") else 0,
                        1 if s.get("is_commentary") else 0,
                        s.get("bitrate"),
                        s.get("width"),
                        s.get("height"),
                        s.get("level"),
                        s.get("color_transfer"),
                        s.get("color_primaries"),
                        s.get("pix_fmt"),
                        json.dumps(s.get("disposition") or {}),
                        json.dumps(s.get("side_data") or []),
                    ),
                )

        # Refresh video_audit_findings
        conn.execute("DELETE FROM video_audit_findings WHERE video_file_id = ?", (video_file_id,))
        for f in findings:
            conn.execute(
                """
                INSERT INTO video_audit_findings (
                    video_file_id, finding_type, code, severity, summary,
                    recommended_action, details_json, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, '{}', 'open', ?)
                """,
                (
                    video_file_id,
                    f["code"],
                    f["code"],
                    f["severity"],
                    f["summary"],
                    f.get("recommended_action") or "",
                    now_iso,
                ),
            )

        updated_row = conn.execute("SELECT * FROM video_files WHERE id = ?", (video_file_id,)).fetchone()
        stored_streams = _load_streams_for_file(conn, video_file_id)
        stored_findings = _load_findings_for_files(conn, [video_file_id]).get(video_file_id, [])

    return {
        "video": _row_to_video_record(updated_row, stored_streams, stored_findings),
        "plan": plan,
        "cache_hit": cache_hit,
    }


def scan_video_libraries(
    *,
    library_filter: Optional[str] = None,  # None | "movie" | "tv"
    force_reprobe: bool = False,
    db_path: Optional[Path] = None,
    settings: Optional[RuntimeSettings] = None,
    probe_fn: Optional[ProbeFn] = None,
) -> dict[str, Any]:
    """Walk /media/movies and /media/tv, probe via ffprobe (with mtime/size cache), and evaluate."""
    cfg = settings or get_settings()
    target_db = db_path or get_db_path()
    init_db(target_db)

    targets: list[tuple[str, Path]] = []
    if library_filter in (None, "", "all", "movie"):
        targets.append(("movie", cfg.movies_root))
    if library_filter in (None, "", "all", "tv"):
        targets.append(("tv", cfg.tv_root))

    scanned_count = 0
    cache_hits = 0
    probed_fresh = 0
    errors_count = 0
    status_counts: dict[str, int] = {
        "DIRECT_PLAY_READY": 0,
        "REMUX_AUDIO_ONLY": 0,
        "VIDEO_TRANSCODE_NEEDED": 0,
        "REVIEW_REQUIRED": 0,
    }
    foreign_count = 0
    roots_present: dict[str, bool] = {}

    for lib_type, root in targets:
        exists = root.exists() and root.is_dir()
        roots_present[lib_type] = exists
        if not exists:
            continue

        for dirpath, dirnames, filenames in os.walk(root):
            # Prune hidden and staging folders
            dirnames[:] = sorted(
                d
                for d in dirnames
                if not d.startswith(".") and d.lower() != "staging"
            )
            for fname in sorted(filenames):
                fpath = Path(dirpath) / fname
                if fpath.suffix.lower() not in VIDEO_EXTENSIONS:
                    continue
                if should_skip_video_path(fpath, staging_root=cfg.staging_root):
                    continue
                res = inspect_and_upsert_video_file(
                    fpath,
                    library_type=lib_type,
                    library_root=root,
                    db_path=target_db,
                    settings=cfg,
                    probe_fn=probe_fn,
                    force_reprobe=force_reprobe,
                )
                scanned_count += 1
                if res["cache_hit"]:
                    cache_hits += 1
                else:
                    probed_fresh += 1
                v = res["video"]
                st = v["roku_status"]
                status_counts[st] = status_counts.get(st, 0) + 1
                if v["is_foreign_film"]:
                    foreign_count += 1
                if v.get("probe_error"):
                    errors_count += 1

    return {
        "status": "completed",
        "scanned_at": _utc_now_iso(),
        "roots_present": roots_present,
        "total_scanned": scanned_count,
        "probed_fresh": probed_fresh,
        "cache_hits": cache_hits,
        "errors": errors_count,
        "foreign_count": foreign_count,
        "status_counts": status_counts,
    }


def list_video_library(
    *,
    status: Optional[str] = None,
    foreign: Optional[bool] = None,
    library: Optional[str] = None,
    q: str = "",
    limit: int = 200,
    offset: int = 0,
    db_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Query video_files catalog with Roku status, foreign-film, library, and text filters."""
    target_db = db_path or get_db_path()
    init_db(target_db)

    clauses: list[str] = []
    params: list[Any] = []

    if status and status.upper() != "ALL":
        clauses.append("roku_status = ?")
        params.append(status.upper())
    if foreign is not None:
        clauses.append("is_foreign_film = ?")
        params.append(1 if foreign else 0)
    if library and library.lower() in {"movie", "tv"}:
        clauses.append("library_type = ?")
        params.append(library.lower())
    if q and q.strip():
        like = f"%{q.strip().lower()}%"
        clauses.append(
            "(LOWER(COALESCE(title, '')) LIKE ? OR LOWER(COALESCE(file_path, path)) LIKE ? "
            "OR LOWER(COALESCE(origin_lang, '')) LIKE ?)"
        )
        params.extend([like, like, like])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    with db_session(target_db) as conn:
        total = int(
            conn.execute(f"SELECT COUNT(*) FROM video_files {where_sql}", params).fetchone()[0]
        )
        rows = conn.execute(
            f"""
            SELECT * FROM video_files
            {where_sql}
            ORDER BY updated_at DESC, id DESC
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()

        # Global summary counts for UI badges
        summary_rows = conn.execute(
            """
            SELECT roku_status, library_type, is_foreign_film, COUNT(*) AS cnt
            FROM video_files
            GROUP BY roku_status, library_type, is_foreign_film
            """
        ).fetchall()
        status_counts: dict[str, int] = {
            "DIRECT_PLAY_READY": 0,
            "REMUX_AUDIO_ONLY": 0,
            "VIDEO_TRANSCODE_NEEDED": 0,
            "REVIEW_REQUIRED": 0,
        }
        library_counts: dict[str, int] = {"movie": 0, "tv": 0}
        foreign_total = 0
        for sr in summary_rows:
            cnt = int(sr["cnt"])
            st_key = str(sr["roku_status"] or "REVIEW_REQUIRED")
            status_counts[st_key] = status_counts.get(st_key, 0) + cnt
            lib_key = str(sr["library_type"] or "movie")
            library_counts[lib_key] = library_counts.get(lib_key, 0) + cnt
            if sr["is_foreign_film"]:
                foreign_total += cnt

        file_ids = [int(r["id"]) for r in rows]
        streams_map = _load_streams_for_files(conn, file_ids) if file_ids else {}
        findings_map = _load_findings_for_files(conn, file_ids) if file_ids else {}

        items = [
            _row_to_video_record(
                r,
                streams_map.get(int(r["id"]), []),
                findings_map.get(int(r["id"]), []),
            )
            for r in rows
        ]

    return {
        "items": items,
        "total": total,
        "counts": {
            "by_status": status_counts,
            "by_library": library_counts,
            "foreign_total": foreign_total,
        },
    }


def get_video_plan(
    video_id: int,
    *,
    keep_lossless: Optional[bool] = None,
    foreign_default_audio: Optional[str] = None,
    db_path: Optional[Path] = None,
    settings: Optional[RuntimeSettings] = None,
) -> Optional[dict[str, Any]]:
    """Build exact before/after stream plan and disk-space preflight for a video_files record."""
    cfg = settings or get_settings()
    target_db = db_path or get_db_path()
    init_db(target_db)

    with db_session(target_db) as conn:
        row = conn.execute("SELECT * FROM video_files WHERE id = ?", (video_id,)).fetchone()
        if row is None:
            return None
        streams = _load_streams_for_file(conn, video_id)
        findings = _load_findings_for_files(conn, [video_id]).get(video_id, [])

    try:
        reasons = tuple(json.loads(row["origin_reasons_json"] or "[]"))
    except (json.JSONDecodeError, KeyError):
        reasons = ()

    origin = OriginClassification(
        origin_lang=str(row["origin_lang"] or "und"),
        origin_confidence=float(row["origin_confidence"] or 0.0),
        origin_source=str(row["origin_source"] or "stream_heuristic"),
        is_foreign_film=bool(row["is_foreign_film"]),
        review_required=bool(row["review_required"]),
        reasons=reasons,
    )

    file_path = Path(str(row["file_path"] or row["path"]))
    plan = evaluate_video_and_build_plan(
        file_path=file_path,
        size_bytes=int(row["size_bytes"] or row["file_size"] or 0),
        overall_bitrate=row["overall_bitrate"],
        streams=streams,
        origin=origin,
        settings=cfg,
        keep_lossless=keep_lossless,
        foreign_default_audio=foreign_default_audio or row["user_default_audio"],
    )

    return {
        "video": _row_to_video_record(row, streams, findings),
        **plan,
    }


def override_video_origin(
    video_id: int,
    *,
    origin_lang: str,
    default_audio: Optional[str] = None,
    db_path: Optional[Path] = None,
    settings: Optional[RuntimeSettings] = None,
) -> Optional[dict[str, Any]]:
    """
    Manual origin override (`PATCH /api/video/{id}/origin`).
    Sets origin_source='user_override', origin_confidence=1.0, unlocks REVIEW_REQUIRED,
    recalculates is_foreign_film + Roku status + findings, and returns updated record + plan.
    """
    cfg = settings or get_settings()
    target_db = db_path or get_db_path()
    init_db(target_db)

    norm_lang = normalize_language_code(origin_lang)
    if norm_lang == "und":
        raise ValueError(f"Unsupported or undetermined origin language: '{origin_lang}'")

    pref_default = None
    if default_audio is not None:
        cleaned = default_audio.strip().lower()
        if cleaned not in {"original", "english"}:
            raise ValueError("default_audio must be 'original' or 'english'")
        pref_default = cleaned

    now_iso = _utc_now_iso()

    with db_write_session(target_db) as conn:
        row = conn.execute("SELECT * FROM video_files WHERE id = ?", (video_id,)).fetchone()
        if row is None:
            return None
        streams = _load_streams_for_file(conn, video_id)

        origin = OriginClassification(
            origin_lang=norm_lang,
            origin_confidence=1.0,
            origin_source="user_override",
            is_foreign_film=(norm_lang != "eng"),
            review_required=False,
            reasons=(f"Manual user override confirmed origin language as {language_display_name(norm_lang)} ({norm_lang})",),
        )

        effective_default = pref_default or row["user_default_audio"] or cfg.foreign_default_audio
        file_path = Path(str(row["file_path"] or row["path"]))
        plan = evaluate_video_and_build_plan(
            file_path=file_path,
            size_bytes=int(row["size_bytes"] or row["file_size"] or 0),
            overall_bitrate=row["overall_bitrate"],
            streams=streams,
            origin=origin,
            settings=cfg,
            foreign_default_audio=effective_default,
        )

        conn.execute(
            """
            UPDATE video_files
            SET origin_lang = ?,
                origin_confidence = ?,
                origin_source = 'user_override',
                is_foreign_film = ?,
                review_required = 0,
                origin_reasons_json = ?,
                roku_status = ?,
                user_default_audio = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                origin.origin_lang,
                origin.origin_confidence,
                1 if origin.is_foreign_film else 0,
                json.dumps(list(origin.reasons)),
                plan["roku_status"],
                effective_default,
                now_iso,
                video_id,
            ),
        )

        conn.execute("DELETE FROM video_audit_findings WHERE video_file_id = ?", (video_id,))
        for f in plan["findings"]:
            conn.execute(
                """
                INSERT INTO video_audit_findings (
                    video_file_id, finding_type, code, severity, summary,
                    recommended_action, details_json, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, '{}', 'open', ?)
                """,
                (
                    video_id,
                    f["code"],
                    f["code"],
                    f["severity"],
                    f["summary"],
                    f.get("recommended_action") or "",
                    now_iso,
                ),
            )

        updated_row = conn.execute("SELECT * FROM video_files WHERE id = ?", (video_id,)).fetchone()
        stored_findings = _load_findings_for_files(conn, [video_id]).get(video_id, [])

    return {
        "video": _row_to_video_record(updated_row, streams, stored_findings),
        "plan": plan,
    }
