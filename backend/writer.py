from __future__ import annotations

import errno
import os
import shutil
from pathlib import Path
from typing import Any, Optional

import mutagen
from mutagen.asf import ASF, ASFUnicodeAttribute
from mutagen.dsf import DSF
from mutagen.flac import FLAC
from mutagen.id3 import ID3, ID3NoHeaderError, TALB, TDRC, TIT2, TPE1, TPE2, TPOS, TRCK
from mutagen.mp4 import MP4

from .artwork import inspect_embedded_artwork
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


def snapshot_audio_file(file_path: Path, library_root: str) -> dict[str, Any]:
    """
    Mandatory snapshot-before-write: serialize logical tags, complete raw tag dictionary,
    file metadata, and artwork inspection into a JSON-ready dict.
    """
    logical = extract_tags_readonly(file_path, library_root=library_root)
    raw_tags = _serialize_raw_tags(file_path)
    art = inspect_embedded_artwork(file_path)
    return {
        "format": logical["format"],
        "artist": logical["artist"],
        "album_artist": logical["album_artist"],
        "album": logical["album"],
        "title": logical["title"],
        "track_no": logical["track_no"],
        "disc_no": logical["disc_no"],
        "year": logical["year"],
        "raw_tags": raw_tags,
        "artwork": {
            "has_artwork": art.has_artwork,
            "width": art.width,
            "height": art.height,
            "size_bytes": art.size_bytes,
            "mime": art.mime,
        },
    }


def _set_or_del_vorbis(tags: Any, key: str, value: Optional[str]) -> None:
    # Remove case-variant duplicates first so tags stay uniform
    for existing_key in list(tags.keys()):
        if str(existing_key).lower() == key.lower():
            del tags[existing_key]
    if value is not None and str(value).strip():
        tags[key] = [str(value).strip()]


def _set_or_del_id3_text(tags: ID3, frame_id: str, frame_cls: Any, value: Optional[str]) -> None:
    tags.delall(frame_id)
    if value is not None and str(value).strip():
        tags.add(frame_cls(encoding=3, text=[str(value).strip()]))


def _write_id3_fields(tags: ID3, fields: dict[str, Any]) -> None:
    if "artist" in fields:
        _set_or_del_id3_text(tags, "TPE1", TPE1, fields["artist"])
    if "album_artist" in fields:
        # Clean legacy TXXX albumartist duplicates so players read canonical TPE2
        for k in [k for k in list(tags.keys()) if k.lower() in {"txxx:albumartist", "txxx:album_artist"}]:
            del tags[k]
        _set_or_del_id3_text(tags, "TPE2", TPE2, fields["album_artist"])
    if "album" in fields:
        _set_or_del_id3_text(tags, "TALB", TALB, fields["album"])
    if "title" in fields:
        _set_or_del_id3_text(tags, "TIT2", TIT2, fields["title"])
    if "track_no" in fields:
        tno = fields["track_no"]
        _set_or_del_id3_text(tags, "TRCK", TRCK, str(tno) if tno is not None else None)
    if "disc_no" in fields:
        dno = fields["disc_no"]
        _set_or_del_id3_text(tags, "TPOS", TPOS, str(dno) if dno is not None else None)
    if "year" in fields:
        yr = fields["year"]
        tags.delall("TYER")
        _set_or_del_id3_text(tags, "TDRC", TDRC, str(yr) if yr is not None else None)


def write_audio_tags(file_path: Path, fields: dict[str, Any]) -> None:
    """
    Write normalized metadata tags across FLAC, MP3 (ID3v2.4), M4A/AAC, Ogg, WMA, and DSF (ID3v2).
    Keys present with `None` values are explicitly removed (enabling exact rollback).
    """
    ext = file_path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported audio format for tag writing: {ext}")

    # AAC raw ADTS files may store ID3 tags directly
    if ext == ".aac":
        try:
            id3 = ID3(str(file_path))
        except ID3NoHeaderError:
            id3 = ID3()
        _write_id3_fields(id3, fields)
        id3.save(str(file_path), v2_version=4)
        return

    audio = mutagen.File(str(file_path), easy=False)
    if audio is None:
        if ext == ".mp3":
            try:
                id3 = ID3(str(file_path))
            except ID3NoHeaderError:
                id3 = ID3()
            _write_id3_fields(id3, fields)
            id3.save(str(file_path), v2_version=4)
            return
        raise RuntimeError(f"Mutagen could not open audio file: {file_path}")

    # FLAC
    if isinstance(audio, FLAC) or ext == ".flac":
        if audio.tags is None:
            audio.add_tags()
        if "artist" in fields:
            _set_or_del_vorbis(audio.tags, "artist", fields["artist"])
        if "album_artist" in fields:
            _set_or_del_vorbis(audio.tags, "album_artist", None)
            _set_or_del_vorbis(audio.tags, "album artist", None)
            _set_or_del_vorbis(audio.tags, "albumartist", fields["album_artist"])
        if "album" in fields:
            _set_or_del_vorbis(audio.tags, "album", fields["album"])
        if "title" in fields:
            _set_or_del_vorbis(audio.tags, "title", fields["title"])
        if "track_no" in fields:
            tno = fields["track_no"]
            _set_or_del_vorbis(audio.tags, "tracknumber", str(tno) if tno is not None else None)
        if "disc_no" in fields:
            dno = fields["disc_no"]
            _set_or_del_vorbis(audio.tags, "discnumber", str(dno) if dno is not None else None)
        if "year" in fields:
            yr = fields["year"]
            _set_or_del_vorbis(audio.tags, "date", str(yr) if yr is not None else None)
        audio.save()
        return

    # MP3 / DSF (ID3v2)
    if ext in {".mp3", ".dsf"} or isinstance(audio, DSF):
        if audio.tags is None:
            audio.add_tags()
        _write_id3_fields(audio.tags, fields)
        if ext == ".mp3":
            audio.save(v2_version=4)
        else:
            audio.save()
        return

    # M4A / MP4
    if isinstance(audio, MP4) or ext == ".m4a":
        if audio.tags is None:
            audio.add_tags()
        text_map = {
            "artist": "\xa9ART",
            "album_artist": "aART",
            "album": "\xa9alb",
            "title": "\xa9nam",
        }
        for logical_key, mp4_key in text_map.items():
            if logical_key in fields:
                val = fields[logical_key]
                if val is not None and str(val).strip():
                    audio.tags[mp4_key] = [str(val).strip()]
                elif mp4_key in audio.tags:
                    del audio.tags[mp4_key]
        if "year" in fields:
            yr = fields["year"]
            if yr is not None:
                audio.tags["\xa9day"] = [str(yr)]
            elif "\xa9day" in audio.tags:
                del audio.tags["\xa9day"]
        if "track_no" in fields:
            tno = fields["track_no"]
            if tno is not None:
                existing_total = 0
                if "trkn" in audio.tags and audio.tags["trkn"]:
                    try:
                        existing_total = int(audio.tags["trkn"][0][1])
                    except Exception:
                        existing_total = 0
                audio.tags["trkn"] = [(int(tno), existing_total)]
            elif "trkn" in audio.tags:
                del audio.tags["trkn"]
        if "disc_no" in fields:
            dno = fields["disc_no"]
            if dno is not None:
                existing_total = 0
                if "disk" in audio.tags and audio.tags["disk"]:
                    try:
                        existing_total = int(audio.tags["disk"][0][1])
                    except Exception:
                        existing_total = 0
                audio.tags["disk"] = [(int(dno), existing_total)]
            elif "disk" in audio.tags:
                del audio.tags["disk"]
        audio.save()
        return

    # Ogg
    if ext == ".ogg":
        if audio.tags is None:
            audio.add_tags()
        if "artist" in fields:
            _set_or_del_vorbis(audio.tags, "artist", fields["artist"])
        if "album_artist" in fields:
            _set_or_del_vorbis(audio.tags, "albumartist", fields["album_artist"])
        if "album" in fields:
            _set_or_del_vorbis(audio.tags, "album", fields["album"])
        if "title" in fields:
            _set_or_del_vorbis(audio.tags, "title", fields["title"])
        if "track_no" in fields:
            tno = fields["track_no"]
            _set_or_del_vorbis(audio.tags, "tracknumber", str(tno) if tno is not None else None)
        if "disc_no" in fields:
            dno = fields["disc_no"]
            _set_or_del_vorbis(audio.tags, "discnumber", str(dno) if dno is not None else None)
        if "year" in fields:
            yr = fields["year"]
            _set_or_del_vorbis(audio.tags, "date", str(yr) if yr is not None else None)
        audio.save()
        return

    # WMA / ASF
    if isinstance(audio, ASF) or ext == ".wma":
        if audio.tags is None:
            audio.add_tags()
        asf_map = {
            "artist": "Author",
            "album_artist": "WM/AlbumArtist",
            "album": "WM/AlbumTitle",
            "title": "Title",
            "track_no": "WM/TrackNumber",
            "disc_no": "WM/PartOfSet",
            "year": "WM/Year",
        }
        for logical_key, asf_key in asf_map.items():
            if logical_key in fields:
                val = fields[logical_key]
                if val is not None and str(val).strip():
                    audio.tags[asf_key] = [ASFUnicodeAttribute(str(val).strip())]
                elif asf_key in audio.tags:
                    del audio.tags[asf_key]
        audio.save()
        return

    raise ValueError(f"No writer handler available for {file_path}")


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
