from __future__ import annotations

import errno
import os
import shutil
from pathlib import Path
from typing import Any, Optional

try:
    import mutagen  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - stdlib-only environment fallback
    mutagen = None  # type: ignore[assignment]

from .music_writer import (
    TagWriteResult,
    detect_magic_container,
    is_appledouble_path,
    read_audio_tags_snapshot,
    restore_audio_tags_snapshot,
    write_audio_tags as _safe_write_audio_tags,
)
from .normalizer import (
    build_target_path,
    clean_whitespace,
    normalize_album_key,
    normalize_artist_key,
    sanitize_filename_segment,
)
from .scanner import SUPPORTED_EXTENSIONS, extract_tags_readonly, parse_configured_roots

SIDECAR_FILENAMES: frozenset[str] = frozenset(
    {
        "cover.jpg",
        "cover.jpeg",
        "cover.png",
        "folder.jpg",
        "folder.jpeg",
        "folder.png",
        "front.jpg",
        "front.jpeg",
        "front.png",
        "albumart.jpg",
        "albumartsmall.jpg",
    }
)


def is_mount_writable(root_path: Path) -> bool:
    """
    Detect whether a mounted music directory is genuinely writable without
    creating any files when mounted read-only (:ro).
    """
    if not root_path.exists() or not root_path.is_dir():
        return False
    # Check filesystem read-only mount flag (POSIX / Linux Docker bind mounts)
    if hasattr(os, "statvfs") and hasattr(os, "ST_RDONLY"):
        try:
            st_vfs = os.statvfs(str(root_path))
            if bool(st_vfs.f_flag & os.ST_RDONLY):
                return False
        except OSError:
            return False
    return os.access(root_path, os.W_OK)


def get_allowed_root_paths(roots: Optional[list[tuple[str, Path]]] = None) -> list[Path]:
    configured = roots if roots is not None else parse_configured_roots()
    return [path_obj.resolve() for _label, path_obj in configured]


def ensure_within_roots(candidate: Path, allowed_roots: list[Path]) -> Path:
    """Strictly confine all filesystem operations inside configured music library roots."""
    if not allowed_roots:
        raise PermissionError("No configured music roots available for write operation")
    resolved = candidate.resolve()
    for root in allowed_roots:
        root_resolved = root.resolve()
        try:
            resolved.relative_to(root_resolved)
            return resolved
        except ValueError:
            continue
    raise PermissionError(f"Path '{resolved}' is outside configured music library roots")


def _serialize_raw_tags(file_path: Path) -> dict[str, Any]:
    """Serialize all non-picture raw tags into a JSON-safe dictionary for lossless snapshots."""
    raw_dump: dict[str, Any] = {}
    ext = file_path.suffix.lower()
    try:
        audio = mutagen.File(str(file_path), easy=False)
    except Exception:
        return raw_dump

    if audio is None or getattr(audio, "tags", None) is None:
        return raw_dump

    tags = audio.tags
    if ext in {".mp3", ".dsf", ".aac"} or hasattr(tags, "getall"):
        for key in list(tags.keys()):
            if str(key).startswith("APIC"):
                continue
            frame = tags.get(key)
            if frame is None:
                continue
            text_attr = getattr(frame, "text", None)
            if isinstance(text_attr, list):
                raw_dump[str(key)] = [str(v) for v in text_attr]
            elif text_attr is not None:
                raw_dump[str(key)] = [str(text_attr)]
            else:
                raw_dump[str(key)] = [str(frame)]
    elif ext == ".m4a":
        for key, val in tags.items():
            if key == "covr":
                continue
            if isinstance(val, list):
                cleaned_list = []
                for item in val:
                    if isinstance(item, tuple):
                        cleaned_list.append(list(item))
                    elif isinstance(item, (bytes, bytearray)):
                        continue
                    else:
                        cleaned_list.append(item)
                raw_dump[str(key)] = cleaned_list
            elif not isinstance(val, (bytes, bytearray)):
                raw_dump[str(key)] = val
    elif ext == ".wma":
        for key, val in tags.items():
            if key == "WM/Picture":
                continue
            vals = val if isinstance(val, list) else [val]
            serialized = []
            for item in vals:
                inner = getattr(item, "value", item)
                if isinstance(inner, (bytes, bytearray)):
                    continue
                serialized.append(str(inner))
            if serialized:
                raw_dump[str(key)] = serialized
    else:
        # VorbisComment (FLAC, Ogg) & fallback
        for key in list(tags.keys()):
            if str(key).lower() == "metadata_block_picture":
                continue
            val = tags.get(key)
            if isinstance(val, list):
                raw_dump[str(key)] = [str(v) for v in val]
            elif val is not None:
                raw_dump[str(key)] = [str(val)]

    return raw_dump


def snapshot_audio_file(file_path: Path | str, library_root: str) -> dict[str, Any]:
    """
    Mandatory snapshot-before-write: serialize logical tags, complete raw tag dictionary,
    MusicBrainz identifiers, file metadata, and artwork inspection into a JSON-ready dict.
    """
    p = Path(file_path)
    logical = extract_tags_readonly(p, library_root=library_root)
    deep_snap = read_audio_tags_snapshot(p)
    try:
        from .artwork import inspect_embedded_artwork

        art = inspect_embedded_artwork(p)
        art_dict = {
            "has_artwork": art.has_artwork,
            "width": art.width,
            "height": art.height,
            "size_bytes": art.size_bytes,
            "mime": art.mime,
        }
    except Exception:
        art_dict = {
            "has_artwork": False,
            "width": None,
            "height": None,
            "size_bytes": 0,
            "mime": None,
        }

    return {
        "format": logical["format"],
        "artist": logical["artist"] if logical["artist"] is not None else deep_snap.get("artist"),
        "album_artist": (
            logical["album_artist"]
            if logical["album_artist"] is not None
            else deep_snap.get("album_artist")
        ),
        "album": logical["album"] if logical["album"] is not None else deep_snap.get("album"),
        "title": logical["title"] if logical["title"] is not None else deep_snap.get("title"),
        "track_no": logical["track_no"] if logical["track_no"] is not None else deep_snap.get("track_no"),
        "disc_no": logical["disc_no"] if logical["disc_no"] is not None else deep_snap.get("disc_no"),
        "year": logical["year"] if logical["year"] is not None else deep_snap.get("year"),
        "raw_tags": deep_snap.get("raw_tags") or _serialize_raw_tags(p),
        "mb_ids": deep_snap.get("mb_ids") or {},
        "id3_version": deep_snap.get("id3_version"),
        "header_snapshot_kind": deep_snap.get("header_snapshot_kind"),
        "header_snapshot_b64": deep_snap.get("header_snapshot_b64"),
        "payload_sha256": deep_snap.get("payload_sha256"),
        "artwork": art_dict,
    }


def write_audio_tags(
    file_path: Path | str,
    fields: dict[str, Any],
    *,
    strip_mb_ids: bool = True,
) -> TagWriteResult:
    """
    Backwards-compatible delegate to `backend.music_writer.write_audio_tags`.
    Writes ID3v2.3 for MP3, uppercase VorbisComment for FLAC/Ogg, MP4Tags for M4A,
    coerces Path, skips AppleDouble, guards magic-byte mismatches, and strips stale
    MusicBrainz IDs when album or album_artist changes.
    """
    result = _safe_write_audio_tags(file_path, fields, strip_mb_ids=strip_mb_ids)
    if result.status == "error":
        raise RuntimeError(result.error or f"Failed writing tags for {file_path}")
    return result


def compute_safe_canonical_path(
    root_path: Path,
    *,
    album_artist: str,
    album: str,
    year: Optional[int],
    disc_no: Optional[int],
    track_no: Optional[int],
    title: Optional[str],
    original_path: Path,
) -> Path:
    """Build Windows-NTFS-sanitized canonical path strictly confined within `root_path`."""
    raw_target = build_target_path(
        root_path.resolve().as_posix(),
        album_artist or "Unknown Artist",
        album or "Untitled Album",
        year,
        disc_no,
        track_no,
        title,
        original_path.as_posix(),
    )
    target = Path(raw_target)
    return ensure_within_roots(target, [root_path])


def _resolve_collision_free_destination(src: Path, dst: Path) -> Path:
    if not dst.exists():
        return dst
    try:
        if src.resolve() == dst.resolve():
            return dst
    except OSError:
        pass
    stem = dst.stem
    suffix = dst.suffix
    parent = dst.parent
    counter = 2
    while True:
        candidate = parent / f"{stem} ({counter}){suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def move_file_atomic(
    src: Path,
    dst: Path,
    allowed_roots: list[Path],
    *,
    allow_overwrite_exact: bool = False,
) -> Path:
    """
    Atomically move a file from `src` to `dst` within `allowed_roots`.
    Uses os.replace on same device and safe copy-then-replace across filesystems.
    """
    src_resolved = ensure_within_roots(src, allowed_roots)
    dst_checked = ensure_within_roots(dst, allowed_roots)

    if not src_resolved.exists():
        raise FileNotFoundError(f"Source file does not exist: {src_resolved}")

    if src_resolved == dst_checked:
        return src_resolved

    final_dst = dst_checked if allow_overwrite_exact else _resolve_collision_free_destination(src_resolved, dst_checked)
    final_dst = ensure_within_roots(final_dst, allowed_roots)
    final_dst.parent.mkdir(parents=True, exist_ok=True)

    try:
        os.replace(str(src_resolved), str(final_dst))
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        # Cross-device safe atomic copy + replace + unlink
        tmp_dst = final_dst.parent / f".{final_dst.name}.{os.getpid()}.tmp"
        shutil.copy2(str(src_resolved), str(tmp_dst))
        os.replace(str(tmp_dst), str(final_dst))
        src_resolved.unlink()

    return final_dst


def _dir_has_audio_files(folder: Path) -> bool:
    if not folder.exists() or not folder.is_dir():
        return False
    for entry in folder.iterdir():
        if entry.is_file() and entry.suffix.lower() in SUPPORTED_EXTENSIONS:
            return True
    return False


def relocate_album_sidecars(
    src_dir: Path,
    dst_dir: Path,
    allowed_roots: list[Path],
) -> list[dict[str, str]]:
    """
    Move album art sidecars (cover.jpg, folder.jpg, etc.) from `src_dir` to `dst_dir`
    once no audio files remain in `src_dir`, recording exact moves for rollback.
    """
    src_resolved = ensure_within_roots(src_dir, allowed_roots)
    dst_resolved = ensure_within_roots(dst_dir, allowed_roots)
    if src_resolved == dst_resolved or not src_resolved.is_dir():
        return []
    if _dir_has_audio_files(src_resolved):
        return []

    moved: list[dict[str, str]] = []
    dst_resolved.mkdir(parents=True, exist_ok=True)
    for entry in sorted(src_resolved.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_file():
            continue
        if entry.name.lower() not in SIDECAR_FILENAMES:
            continue
        target = ensure_within_roots(dst_resolved / entry.name, allowed_roots)
        if target.exists():
            # Keep existing destination sidecar intact; do not destroy source unless moved
            continue
        actual = move_file_atomic(entry, target, allowed_roots)
        moved.append({"from": entry.as_posix(), "to": actual.as_posix()})
    return moved


def prune_empty_directories(start_dir: Path, stop_root: Path) -> list[str]:
    """Prune newly emptied directories upward strictly below `stop_root`."""
    pruned: list[str] = []
    stop_resolved = stop_root.resolve()
    current = start_dir.resolve()

    while current != stop_resolved:
        try:
            current.relative_to(stop_resolved)
        except ValueError:
            break
        if not current.exists() or not current.is_dir():
            current = current.parent
            continue
        try:
            if any(current.iterdir()):
                break
            current.rmdir()
            pruned.append(current.as_posix())
        except OSError:
            break
        current = current.parent
    return pruned


def find_matching_control4_track(
    control4_tracks: list[dict[str, Any]],
    *,
    artist: Optional[str],
    album_artist: Optional[str],
    album: Optional[str],
    title: Optional[str],
    track_no: Optional[int],
    disc_no: Optional[int],
) -> Optional[dict[str, Any]]:
    """
    Find a matching track inside `/music/control4` by normalized album + title
    (or album + disc/track number + primary artist) so canonical tag & cover art
    fixes can be mirrored without duplicating files in Jellyfin.
    """
    if not control4_tracks:
        return None
    target_album_key = normalize_album_key(album)
    target_title_key = clean_whitespace(title or "").lower()
    target_artist_key = normalize_artist_key(album_artist or artist)

    best_match: Optional[dict[str, Any]] = None
    best_score = 0

    for c4 in control4_tracks:
        c4_album_key = normalize_album_key(c4.get("album"))
        c4_title_key = clean_whitespace(c4.get("title") or "").lower()
        c4_artist_key = normalize_artist_key(c4.get("album_artist") or c4.get("artist"))

        if target_album_key and c4_album_key and target_album_key != c4_album_key:
            continue

        score = 0
        if target_album_key and c4_album_key == target_album_key:
            score += 40
        if target_title_key and c4_title_key and target_title_key == c4_title_key:
            score += 45
        if target_artist_key and c4_artist_key and target_artist_key == c4_artist_key:
            score += 15
        if track_no is not None and c4.get("track_no") == track_no:
            if (disc_no or 1) == (c4.get("disc_no") or 1):
                score += 20

        # Require strong album + (title OR track_no + artist) correlation
        if score >= 75 and score > best_score:
            best_score = score
            best_match = c4

    return best_match


__all__ = [
    "SIDECAR_FILENAMES",
    "compute_safe_canonical_path",
    "ensure_within_roots",
    "find_matching_control4_track",
    "get_allowed_root_paths",
    "is_mount_writable",
    "move_file_atomic",
    "prune_empty_directories",
    "relocate_album_sidecars",
    "sanitize_filename_segment",
    "snapshot_audio_file",
    "write_audio_tags",
]
