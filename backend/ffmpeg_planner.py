from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional

from .foreign_detector import language_display_name, normalize_language_code

KEEP_CONTAINERS: frozenset[str] = frozenset({".mkv", ".mp4"})
REMUX_TO_MKV_CONTAINERS: frozenset[str] = frozenset({".avi", ".ts", ".m4v"})
SUPPORTED_HW_ACCELS: frozenset[str] = frozenset({"cpu", "nvenc", "qsv"})


@dataclass(frozen=True)
class FfmpegCommandSpec:
    cmd: tuple[str, ...]
    source_path: str
    output_path: str
    target_container: str
    video_mode: str  # "copy" | "transcode_h264" | "transcode_hevc"
    hw_accel: str
    expected_video_streams: int
    expected_audio_streams: int
    expected_subtitle_streams: int
    planned_audio: tuple[dict[str, Any], ...]
    planned_subtitles: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "cmd": list(self.cmd),
            "source_path": self.source_path,
            "output_path": self.output_path,
            "target_container": self.target_container,
            "video_mode": self.video_mode,
            "hw_accel": self.hw_accel,
            "expected_video_streams": self.expected_video_streams,
            "expected_audio_streams": self.expected_audio_streams,
            "expected_subtitle_streams": self.expected_subtitle_streams,
            "planned_audio": list(self.planned_audio),
            "planned_subtitles": list(self.planned_subtitles),
        }


def resolve_target_output_path(source_path: Path) -> Path:
    """
    Container handling policy:
      - Preserve `.mkv` and `.mp4` extensions in place.
      - Remux `.avi` and `.ts` (and other legacy containers) into `.mkv` beside source.
    """
    suffix = source_path.suffix.lower()
    if suffix in KEEP_CONTAINERS:
        return source_path
    return source_path.with_suffix(".mkv")


def resolve_staging_work_path(
    *,
    job_id: int,
    source_path: Path,
    staging_root: Path,
    use_staging: bool,
) -> tuple[Path, Path]:
    """
    Return `(temp_work_path, final_target_path)`.
    When `use_staging` is True, temp output lives in `/staging/work/<job_id>.roku.<ext>`.
    When `use_staging` is False, temp output lives beside the target file as `.<stem>.mm_tmp_<job_id>.<ext>`.
    """
    final_target = resolve_target_output_path(source_path)
    out_ext = final_target.suffix.lower() or ".mkv"
    if use_staging:
        work_path = staging_root / "work" / f"{job_id}.roku{out_ext}"
    else:
        work_path = final_target.parent / f".{final_target.stem}.mm_tmp_{job_id}{out_ext}"
    return work_path, final_target


def _clean_audio_title(track: Mapping[str, Any], lang_code: str) -> str:
    lang_name = language_display_name(lang_code)
    role = str(track.get("role") or "").lower()
    target_codec = str(track.get("target_codec") or track.get("source_codec") or "ac3").upper()
    if target_codec == "DCA":
        target_codec = "DTS"

    if role == "surround_5_1":
        return f"{lang_name} 5.1 ({target_codec})"
    if role == "stereo_2_0":
        ch = int(track.get("target_channels") or 2)
        layout = "Stereo" if ch == 2 else f"{ch}.0"
        return f"{lang_name} {layout} ({target_codec})"
    if role == "lossless_htpc":
        return f"{lang_name} Lossless ({target_codec})"
    existing = str(track.get("title") or "").strip()
    return existing or f"{lang_name} ({target_codec})"


def _clean_subtitle_title(sub: Mapping[str, Any], lang_code: str) -> str:
    lang_name = language_display_name(lang_code)
    if bool(sub.get("is_forced")):
        return f"{lang_name} Forced"
    if bool(sub.get("is_hearing_impaired")):
        return f"{lang_name} SDH"
    return lang_name


def _is_4k_or_hdr10(video_entry: Mapping[str, Any]) -> bool:
    width = int(video_entry.get("width") or 0)
    height = int(video_entry.get("height") or 0)
    color_transfer = str(video_entry.get("color_transfer") or "").strip().lower()
    return width >= 3840 or height >= 2160 or color_transfer in {"smpte2084", "arib-std-b67"}


def _build_video_transcode_args(
    video_entry: Mapping[str, Any],
    *,
    hw_accel: str,
) -> tuple[list[str], str]:
    """
    Build opt-in video transcode args when source codec is incompatible with Roku.
    Default encoder: software CPU (`libx264` for 1080p SDR, `libx265` 10-bit for 4K/HDR10).
    """
    accel = hw_accel if hw_accel in SUPPORTED_HW_ACCELS else "cpu"
    use_hevc = _is_4k_or_hdr10(video_entry)
    color_transfer = str(video_entry.get("color_transfer") or "").strip().lower()
    color_primaries = str(video_entry.get("color_primaries") or "").strip().lower()

    if use_hevc:
        if accel == "nvenc":
            args = ["-c:v", "hevc_nvenc", "-cq", "19", "-preset", "p5", "-pix_fmt", "p010le"]
        elif accel == "qsv":
            args = ["-c:v", "hevc_qsv", "-global_quality", "19", "-preset", "medium", "-pix_fmt", "p010le"]
        else:
            args = ["-c:v", "libx265", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p10le"]

        if color_transfer == "smpte2084" or color_primaries == "bt2020":
            args.extend(
                [
                    "-color_primaries",
                    color_primaries or "bt2020",
                    "-color_trc",
                    color_transfer or "smpte2084",
                    "-colorspace",
                    "bt2020nc",
                ]
            )
        return args, "transcode_hevc"

    if accel == "nvenc":
        args = [
            "-c:v",
            "h264_nvenc",
            "-cq",
            "19",
            "-preset",
            "p5",
            "-pix_fmt",
            "yuv420p",
            "-profile:v",
            "high",
            "-level",
            "4.1",
        ]
    elif accel == "qsv":
        args = [
            "-c:v",
            "h264_qsv",
            "-global_quality",
            "19",
            "-preset",
            "medium",
            "-pix_fmt",
            "yuv420p",
            "-profile:v",
            "high",
            "-level",
            "4.1",
        ]
    else:
        args = [
            "-c:v",
            "libx264",
            "-crf",
            "18",
            "-preset",
            "slow",
            "-pix_fmt",
            "yuv420p",
            "-profile:v",
            "high",
            "-level",
            "4.1",
        ]
    return args, "transcode_h264"


def build_ffmpeg_command(
    *,
    plan: Mapping[str, Any],
    source_path: Path,
    output_path: Path,
    allow_video_transcode: bool = False,
    hw_accel: str = "cpu",
    ffmpeg_bin: Optional[str] = None,
) -> FfmpegCommandSpec:
    """
    Construct deterministic list-based `ffmpeg` CLI arguments from a Pass 4 VideoPlan.
    Never uses shell strings or `shell=True`.
    """
    origin = plan.get("origin") if isinstance(plan.get("origin"), Mapping) else {}
    roku_status = str(plan.get("roku_status") or "")
    review_required = bool(origin.get("review_required")) or roku_status == "REVIEW_REQUIRED"
    if review_required:
        raise ValueError(
            "Video is locked in REVIEW_REQUIRED; confirm origin language before running FFmpeg."
        )

    video_transcode_needed = bool(plan.get("video_transcode_needed")) or (
        roku_status == "VIDEO_TRANSCODE_NEEDED"
    )
    if video_transcode_needed and not allow_video_transcode:
        raise ValueError(
            "Video requires transcoding (VIDEO_TRANSCODE_NEEDED); explicit allow_video_transcode=True opt-in is required."
        )

    after_plan = plan.get("after_plan") if isinstance(plan.get("after_plan"), Mapping) else {}
    before_streams = plan.get("before_streams") if isinstance(plan.get("before_streams"), list) else []
    planned_video = after_plan.get("video") if isinstance(after_plan.get("video"), list) else []
    planned_audio = after_plan.get("audio") if isinstance(after_plan.get("audio"), list) else []
    planned_subs = after_plan.get("subtitles") if isinstance(after_plan.get("subtitles"), list) else []

    if not planned_video:
        raise ValueError("VideoPlan contains no primary video stream to map.")
    if not planned_audio:
        raise ValueError("VideoPlan contains no planned audio streams to map.")

    # Ensure Foreign-Origin safety before even invoking FFmpeg
    is_foreign = bool(origin.get("is_foreign_film"))
    origin_lang = normalize_language_code(origin.get("origin_lang"))
    if is_foreign and origin_lang not in {"eng", "und"}:
        planned_langs = {normalize_language_code(t.get("language")) for t in planned_audio}
        if origin_lang not in planned_langs:
            raise ValueError(
                f"Foreign-film protection refused plan: original language '{origin_lang}' is missing from planned audio."
            )

    binary = ffmpeg_bin or shutil.which("ffmpeg") or "ffmpeg"
    accel = (hw_accel or "cpu").strip().lower()
    if accel not in SUPPORTED_HW_ACCELS:
        accel = "cpu"

    out_ext = output_path.suffix.lower() or ".mkv"
    target_container = out_ext.lstrip(".")

    args: list[str] = [
        binary,
        "-hide_banner",
        "-y",
        "-nostats",
        "-loglevel",
        "warning",
        "-progress",
        "pipe:1",
        "-i",
        str(source_path),
        "-map_metadata",
        "0",
        "-map_chapters",
        "0",
    ]

    # ------------------------------------------------------------------
    # 1. Video stream mapping & codec policy
    # ------------------------------------------------------------------
    primary_video = planned_video[0]
    primary_idx = primary_video.get("source_stream_index")
    first_video_stream = next(
        (s for s in before_streams if str(s.get("codec_type") or "") == "video"),
        None,
    )
    if (
        primary_idx is None
        or first_video_stream is None
        or int(first_video_stream.get("stream_index", primary_idx)) == int(primary_idx)
    ):
        args.extend(["-map", "0:v:0"])
    else:
        args.extend(["-map", f"0:{int(primary_idx)}"])

    if video_transcode_needed:
        v_codec_args, video_mode = _build_video_transcode_args(primary_video, hw_accel=accel)
        args.extend(v_codec_args)
    else:
        args.extend(["-c:v", "copy"])
        video_mode = "copy"

    # Normalize video disposition: default=1, forced=0 (clears bogus forced flags on video)
    args.extend(["-disposition:v:0", "default"])

    # ------------------------------------------------------------------
    # 2. Audio stream mapping, encoding & metadata policy
    # ------------------------------------------------------------------
    # Ensure Track 0 is default and all subsequent tracks have disposition 0
    ordered_audio = list(planned_audio)
    # If HTPC lossless track is present, guarantee it sits last so Roku selects AC3/AAC Track 0
    ordered_audio.sort(key=lambda t: 1 if str(t.get("role") or "") == "lossless_htpc" else 0)

    for idx, track in enumerate(ordered_audio):
        src_idx = int(track["source_stream_index"])
        action = str(track.get("action") or "COPY").upper()
        lang_code = normalize_language_code(track.get("language"))
        if lang_code == "und":
            lang_code = origin_lang if origin_lang != "und" else "eng"

        args.extend(["-map", f"0:{src_idx}"])

        if action in {"COPY", "KEEP_PROTECTED"}:
            args.extend([f"-c:a:{idx}", "copy"])
        elif action == "CONVERT_AC3_5_1":
            args.extend([f"-c:a:{idx}", "ac3", f"-ac:a:{idx}", "6", f"-b:a:{idx}", "640k"])
        elif action in {"DOWNMIX_AAC_2_0", "CONVERT_AAC_2_0"}:
            args.extend([f"-c:a:{idx}", "aac", f"-ac:a:{idx}", "2", f"-b:a:{idx}", "256k"])
        else:
            # Safe fallback based on target_codec/target_channels
            t_codec = str(track.get("target_codec") or "ac3").lower()
            t_ch = int(track.get("target_channels") or 2)
            t_br = "640k" if t_codec == "ac3" and t_ch >= 6 else "256k"
            args.extend([f"-c:a:{idx}", t_codec, f"-ac:a:{idx}", str(t_ch), f"-b:a:{idx}", t_br])

        clean_title = _clean_audio_title(track, lang_code)
        args.extend([f"-metadata:s:a:{idx}", f"language={lang_code}"])
        args.extend([f"-metadata:s:a:{idx}", f"title={clean_title}"])
        args.extend([f"-disposition:a:{idx}", "default" if idx == 0 else "0"])

    # ------------------------------------------------------------------
    # 3. Subtitle stream mapping & disposition policy
    # ------------------------------------------------------------------
    if planned_subs:
        args.extend(["-disposition:s", "0"])
    for s_idx, sub in enumerate(planned_subs):
        src_idx = int(sub["source_stream_index"])
        sub_lang = normalize_language_code(sub.get("language"))
        if sub_lang == "und":
            sub_lang = "eng"
        sub_codec = str(sub.get("codec_name") or "").lower()
        sub_title = _clean_subtitle_title(sub, sub_lang)

        args.extend(["-map", f"0:{src_idx}"])
        if target_container == "mp4" and sub_codec in {"subrip", "srt", "webvtt", "vtt"}:
            args.extend([f"-c:s:{s_idx}", "mov_text"])
        else:
            args.extend([f"-c:s:{s_idx}", "copy"])
        args.extend([f"-metadata:s:s:{s_idx}", f"language={sub_lang}"])
        args.extend([f"-metadata:s:s:{s_idx}", f"title={sub_title}"])
        if bool(sub.get("is_forced")):
            args.extend([f"-disposition:s:{s_idx}", "forced"])
        else:
            args.extend([f"-disposition:s:{s_idx}", "0"])

    # Container-specific muxing options
    if target_container == "mp4":
        args.extend(["-movflags", "+faststart"])
    else:
        # Matroska's default_mode=infer auto-marks the first subtitle stream default=1;
        # infer_no_subs ensures cleared subtitle dispositions stay default=0 on Roku.
        args.extend(["-default_mode", "infer_no_subs", "-max_muxing_queue_size", "4096"])

    args.append(str(output_path))

    return FfmpegCommandSpec(
        cmd=tuple(args),
        source_path=str(source_path),
        output_path=str(output_path),
        target_container=target_container,
        video_mode=video_mode,
        hw_accel=accel,
        expected_video_streams=1,
        expected_audio_streams=len(ordered_audio),
        expected_subtitle_streams=len(planned_subs),
        planned_audio=tuple(dict(t) for t in ordered_audio),
        planned_subtitles=tuple(dict(s) for s in planned_subs),
    )


__all__ = [
    "FfmpegCommandSpec",
    "KEEP_CONTAINERS",
    "REMUX_TO_MKV_CONTAINERS",
    "SUPPORTED_HW_ACCELS",
    "build_ffmpeg_command",
    "resolve_staging_work_path",
    "resolve_target_output_path",
]
