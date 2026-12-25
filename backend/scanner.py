from __future__ import annotations

import json
import os
import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Optional

try:
    import mutagen  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - fallback for stdlib-only test environments
    mutagen = None  # type: ignore[assignment]

from .db import db_session, init_db

if TYPE_CHECKING:
    from .models import MountStatus

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {".flac", ".mp3", ".m4a", ".aac", ".ogg", ".wma", ".dsf"}
)

DEFAULT_ROOTS_SPEC = "jellyfin=/music/jellyfin,control4=/music/control4"

_GUEST_SPLIT_RE = re.compile(
    r"\s+(?:feat\.?|ft\.?|featuring|with|x|&)\s+|\s*[,;]\s*(?:feat\.?|ft\.?|featuring)\s+",
    re.IGNORECASE,
)
_GUEST_DETECT_RE = re.compile(
    r"(?:\b(?:feat\.?|ft\.?|featuring|with)\b|\s+x\s+)",
    re.IGNORECASE,
)
_SMART_QUOTES_TRANS = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
    }
)
_PUNCT_RE = re.compile(r"[^a-z0-9\s]")
_SPACE_RE = re.compile(r"\s+")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_configured_roots(roots_spec: Optional[str] = None) -> list[tuple[str, Path]]:
    spec = roots_spec if roots_spec is not None else os.environ.get("MUSIC_CURATOR_ROOTS", DEFAULT_ROOTS_SPEC)
    roots: list[tuple[str, Path]] = []
    for entry in spec.split(","):
        cleaned = entry.strip()
        if not cleaned:
            continue
        if "=" in cleaned:
            label, raw_path = cleaned.split("=", 1)
            label = label.strip() or Path(raw_path.strip()).name or "library"
            path_obj = Path(raw_path.strip())
        else:
            path_obj = Path(cleaned)
            label = path_obj.name or "library"
        roots.append((label, path_obj))
    return roots


def _check_dir_writable(path_obj: Path) -> bool:
    if not path_obj.exists() or not path_obj.is_dir():
        return False
    if hasattr(os, "statvfs") and hasattr(os, "ST_RDONLY"):
        try:
            st_vfs = os.statvfs(str(path_obj))
            if bool(st_vfs.f_flag & os.ST_RDONLY):
                return False
        except OSError:
            return False
    return os.access(path_obj, os.W_OK)


def get_mount_statuses(roots: Optional[list[tuple[str, Path]]] = None) -> list[MountStatus]:
    from .models import MountStatus

    resolved_roots = roots if roots is not None else parse_configured_roots()
    statuses: list[MountStatus] = []
    for label, path_obj in resolved_roots:
        exists = path_obj.exists() and path_obj.is_dir()
        readable = exists and os.access(path_obj, os.R_OK)
        writable = exists and _check_dir_writable(path_obj)
        statuses.append(
            MountStatus(
                label=label,
                path=path_obj.as_posix(),
                exists=exists,
                readable=readable,
                writable=writable,
                read_only_enforced=not writable,
            )
        )
    return statuses


def _clean_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, list):
        if not value:
            return None
        value = value[0]
    if hasattr(value, "text"):
        text_attr = value.text
        if isinstance(text_attr, list):
            value = text_attr[0] if text_attr else None
        else:
            value = text_attr
    if hasattr(value, "value"):
        value = value.value
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _parse_int_prefix(value: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, tuple) and value:
        try:
            num = int(value[0])
            return num if num > 0 else None
        except (TypeError, ValueError):
            return None
    if isinstance(value, list) and value:
        return _parse_int_prefix(value[0])
    text = _clean_text(value)
    if not text:
        return None
    match = re.match(r"^\s*(\d+)", text)
    if not match:
        return None
    try:
        num = int(match.group(1))
        return num if num > 0 else None
    except ValueError:
        return None


def _parse_year(value: Any) -> Optional[int]:
    text = _clean_text(value)
    if not text:
        return None
    match = re.search(r"(\d{4})", text)
    if not match:
        return None
    year = int(match.group(1))
    return year if 1000 <= year <= 2999 else None


def _first_tag(tags: Any, keys: Iterable[str]) -> Any:
    if tags is None:
        return None
    for key in keys:
        if key in tags:
            val = tags.get(key)
            if val is not None:
                return val
    # Case-insensitive fallback for Vorbis/APE/ASF keys
    if hasattr(tags, "keys"):
        lowered = {str(k).lower(): k for k in tags.keys()}
        for key in keys:
            matched = lowered.get(key.lower())
            if matched is not None:
                return tags.get(matched)
    return None


def extract_tags_readonly(file_path: Path, library_root: str) -> dict[str, Any]:
    """Read embedded metadata strictly read-only via mutagen."""
    stat = file_path.stat()
    ext = file_path.suffix.lower()
    fmt = ext.lstrip(".")

    artist: Optional[str] = None
    album_artist: Optional[str] = None
    album: Optional[str] = None
    title: Optional[str] = None
    track_no: Optional[int] = None
    disc_no: Optional[int] = None
    year: Optional[int] = None
    bitrate: Optional[int] = None

    header_error: Optional[str] = None
    try:
        with file_path.open("rb") as fh:
            magic = fh.read(16)
    except OSError as exc:
        magic = b""
        header_error = f"Unable to read file header: {exc}"

    if header_error is None and ext == ".mp3" and len(magic) >= 8 and magic[4:8] == b"ftyp":
        header_error = "M4A-as-MP3: ISO BMFF 'ftyp' container header inside .mp3 file"

    audio = None
    if mutagen is not None:
        try:
            audio = mutagen.File(str(file_path), easy=False)
        except Exception as exc:
            audio = None
            if header_error is None:
                header_error = str(exc) or exc.__class__.__name__

        if audio is None and header_error is None:
            header_error = "Unable to open audio header via mutagen (can't sync to MPEG frame or corrupt container)"
        elif audio is not None and header_error is None and ext == ".mp3" and audio.__class__.__name__ == "MP4":
            header_error = "M4A-as-MP3: MP4/M4A stream disguised with .mp3 extension"
    elif header_error is None and ext == ".mp3":
        has_id3 = magic.startswith(b"ID3")
        has_sync = len(magic) >= 2 and magic[0] == 0xFF and (magic[1] & 0xE0) == 0xE0
        if not (has_id3 or has_sync):
            header_error = "Unable to open audio header (can't sync to MPEG frame or corrupt container)"

    if audio is not None:
        info = getattr(audio, "info", None)
        if info is not None and getattr(info, "bitrate", None):
            try:
                raw_br = int(info.bitrate)
                bitrate = raw_br // 1000 if raw_br > 1000 else raw_br
            except (TypeError, ValueError):
                bitrate = None

        tags = getattr(audio, "tags", None)
        if tags is not None:
            # ID3v2 (.mp3, .dsf, .aac with ID3)
            if ext in {".mp3", ".dsf", ".aac"} or hasattr(tags, "getall"):
                artist = _clean_text(_first_tag(tags, ("TPE1", "artist")))
                album_artist = _clean_text(
                    _first_tag(tags, ("TPE2", "TXXX:ALBUMARTIST", "TXXX:albumartist", "albumartist"))
                )
                album = _clean_text(_first_tag(tags, ("TALB", "album")))
                title = _clean_text(_first_tag(tags, ("TIT2", "title")))
                track_no = _parse_int_prefix(_first_tag(tags, ("TRCK", "tracknumber")))
                disc_no = _parse_int_prefix(_first_tag(tags, ("TPOS", "discnumber")))
                year = _parse_year(_first_tag(tags, ("TDRC", "TYER", "TDOR", "date")))
            # MP4 / M4A
            elif ext == ".m4a":
                artist = _clean_text(_first_tag(tags, ("\xa9ART", "artist")))
                album_artist = _clean_text(_first_tag(tags, ("aART", "albumartist")))
                album = _clean_text(_first_tag(tags, ("\xa9alb", "album")))
                title = _clean_text(_first_tag(tags, ("\xa9nam", "title")))
                track_no = _parse_int_prefix(_first_tag(tags, ("trkn",)))
                disc_no = _parse_int_prefix(_first_tag(tags, ("disk",)))
                year = _parse_year(_first_tag(tags, ("\xa9day",)))
            # ASF / WMA
            elif ext == ".wma":
                artist = _clean_text(_first_tag(tags, ("Author", "artist")))
                album_artist = _clean_text(_first_tag(tags, ("WM/AlbumArtist", "albumartist")))
                album = _clean_text(_first_tag(tags, ("WM/AlbumTitle", "album")))
                title = _clean_text(_first_tag(tags, ("Title", "title")))
                track_no = _parse_int_prefix(_first_tag(tags, ("WM/TrackNumber", "WM/Track")))
                disc_no = _parse_int_prefix(_first_tag(tags, ("WM/PartOfSet",)))
                year = _parse_year(_first_tag(tags, ("WM/Year",)))
            # VorbisComment (.flac, .ogg) & generic fallback
            else:
                artist = _clean_text(_first_tag(tags, ("artist", "performer")))
                album_artist = _clean_text(
                    _first_tag(tags, ("albumartist", "album_artist", "album artist"))
                )
                album = _clean_text(_first_tag(tags, ("album",)))
                title = _clean_text(_first_tag(tags, ("title",)))
                track_no = _parse_int_prefix(_first_tag(tags, ("tracknumber", "track")))
                disc_no = _parse_int_prefix(_first_tag(tags, ("discnumber", "disc")))
                year = _parse_year(_first_tag(tags, ("date", "year", "originaldate")))

    return {
        "path": file_path.as_posix(),
        "library_root": library_root,
        "folder_path": file_path.parent.as_posix(),
        "format": fmt,
        "artist": artist,
        "album_artist": album_artist,
        "album": album,
        "title": title,
        "track_no": track_no,
        "disc_no": disc_no,
        "year": year,
        "bitrate": bitrate,
        "mtime": float(stat.st_mtime),
        "file_size": int(stat.st_size),
        "header_error": header_error,
    }


def has_guest_token(name: Optional[str]) -> bool:
    if not name:
        return False
    return bool(_GUEST_DETECT_RE.search(name))


def normalize_artist_key(name: Optional[str]) -> str:
    if not name:
        return ""
    cleaned = name.translate(_SMART_QUOTES_TRANS).strip().lower()
    if not cleaned:
        return ""
    # Protect AC/DC style slash bands before stripping punctuation
    if re.fullmatch(r"ac\s*[/\\-]\s*dc", cleaned):
        return "acdc"
    # Strip trailing guest credits for primary micro-duplicate grouping
    primary = _GUEST_SPLIT_RE.split(cleaned, maxsplit=1)[0].strip()
    if not primary:
        primary = cleaned
    if primary.startswith("the ") and len(primary) > 4:
        primary = primary[4:].strip()
    primary = _PUNCT_RE.sub(" ", primary)
    primary = _SPACE_RE.sub(" ", primary).strip()
    return primary


def normalize_album_key(album: Optional[str]) -> str:
    if not album:
        return ""
    cleaned = album.translate(_SMART_QUOTES_TRANS).strip().lower()
    cleaned = _SPACE_RE.sub(" ", cleaned)
    return cleaned


def is_missing_or_noisy_album_artist(album_artist: Optional[str], artist: Optional[str]) -> tuple[bool, Optional[str]]:
    if not album_artist or not album_artist.strip():
        return True, "Missing Album Artist tag"
    if artist and album_artist.strip() == artist.strip() and has_guest_token(album_artist):
        return True, "Album Artist falls back to noisy track Artist containing guest credit"
    return False, None


def run_audit_detectors(conn: sqlite3.Connection, scan_run_id: int) -> None:
    conn.execute("DELETE FROM audit_issues WHERE scan_run_id = ?", (scan_run_id,))
    rows = conn.execute(
        """
        SELECT id, path, library_root, folder_path, format, artist, album_artist,
               album, title, track_no, disc_no, year, bitrate
        FROM tracks
        WHERE scan_run_id = ?
        """,
        (scan_run_id,),
    ).fetchall()

    issues_to_insert: list[tuple[int, str, str, str, str, str, str]] = []

    # 1. Missing Album Artist detector
    for row in rows:
        flagged, reason = is_missing_or_noisy_album_artist(row["album_artist"], row["artist"])
        if flagged and reason:
            display = row["title"] or Path(row["path"]).name
            details = {
                "track_id": row["id"],
                "path": row["path"],
                "artist": row["artist"],
                "album_artist": row["album_artist"],
                "album": row["album"],
                "reason": reason,
            }
            issues_to_insert.append(
                (
                    scan_run_id,
                    "missing_album_artist",
                    f"track:{row['id']}",
                    display,
                    "warning",
                    reason,
                    json.dumps(details),
                )
            )

    # 2. Split Album detector (1-2 track albums OR shared album with differing album_artist)
    albums_by_key: dict[tuple[str, str], list[sqlite3.Row]] = defaultdict(list)
    albums_by_folder: dict[tuple[str, str, str], list[sqlite3.Row]] = defaultdict(list)

    for row in rows:
        alb_norm = normalize_album_key(row["album"])
        if not alb_norm:
            continue
        albums_by_key[(row["library_root"], alb_norm)].append(row)
        albums_by_folder[(row["library_root"], row["folder_path"], alb_norm)].append(row)

    flagged_album_keys: set[str] = set()
    for (lib_root, alb_norm), group in albums_by_key.items():
        reasons: list[str] = []
        distinct_aa = sorted({(r["album_artist"] or "").strip() or "(missing)" for r in group})
        distinct_folders = sorted({r["folder_path"] for r in group})

        if len(group) <= 2:
            reasons.append(f"Fragmented album with only {len(group)} track{'s' if len(group) != 1 else ''}")

        if len(distinct_aa) > 1:
            reasons.append(
                f"Shared album title across {len(distinct_aa)} differing Album Artist values"
            )

        # Check per-folder differing album_artist for the same album
        for folder in distinct_folders:
            folder_tracks = albums_by_folder[(lib_root, folder, alb_norm)]
            folder_aa = sorted({(r["album_artist"] or "").strip() or "(missing)" for r in folder_tracks})
            if len(folder_aa) > 1:
                msg = f"Folder has conflicting Album Artist tags ({', '.join(folder_aa[:4])})"
                if msg not in reasons:
                    reasons.append(msg)

        if reasons:
            entity_key = f"{lib_root}::{alb_norm}"
            flagged_album_keys.add(entity_key)
            display_album = group[0]["album"] or alb_norm
            details = {
                "library_root": lib_root,
                "album": display_album,
                "track_count": len(group),
                "distinct_album_artists": distinct_aa,
                "folders": distinct_folders,
                "reasons": reasons,
            }
            issues_to_insert.append(
                (
                    scan_run_id,
                    "split_album",
                    entity_key,
                    display_album,
                    "error" if len(distinct_aa) > 1 else "warning",
                    "; ".join(reasons),
                    json.dumps(details),
                )
            )

    # 3. Artist Micro-Duplicates detector
    variant_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for row in rows:
        observed_names = set()
        for candidate in (row["album_artist"], row["artist"]):
            if candidate and candidate.strip():
                observed_names.add(candidate)
        for raw_name in observed_names:
            key = normalize_artist_key(raw_name)
            if key:
                variant_counts[key][raw_name] += 1

    for norm_key, variants_map in variant_counts.items():
        if len(variants_map) > 1:
            sorted_variants = sorted(variants_map.items(), key=lambda kv: (-kv[1], kv[0].lower()))
            canonical_guess = sorted_variants[0][0]
            details = {
                "artist_key": norm_key,
                "canonical_guess": canonical_guess,
                "variants": [{"name": name, "track_count": count} for name, count in sorted_variants],
            }
            issues_to_insert.append(
                (
                    scan_run_id,
                    "artist_duplicate",
                    f"artist:{norm_key}",
                    canonical_guess,
                    "warning",
                    f"{len(sorted_variants)} artist string variants detected",
                    json.dumps(details),
                )
            )

    if issues_to_insert:
        conn.executemany(
            """
            INSERT INTO audit_issues (
                scan_run_id, issue_type, entity_key, display_name, severity, summary, details_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            issues_to_insert,
        )


def _discover_audio_files(roots: list[tuple[str, Path]]) -> list[tuple[str, Path]]:
    from .folder_classifier import is_appledouble_or_junk

    discovered: list[tuple[str, Path]] = []
    for label, root_path in roots:
        if not root_path.exists() or not root_path.is_dir():
            continue
        root_resolved = root_path.resolve()
        for dirpath, _dirnames, filenames in os.walk(root_resolved, followlinks=False):
            current_dir = Path(dirpath)
            for fname in sorted(filenames):
                if is_appledouble_or_junk(fname):
                    continue
                candidate = current_dir / fname
                if candidate.suffix.lower() not in SUPPORTED_EXTENSIONS:
                    continue
                try:
                    resolved_file = candidate.resolve()
                    resolved_file.relative_to(root_resolved)
                except (OSError, ValueError):
                    continue
                discovered.append((label, resolved_file))
    return discovered


def create_scan_run(db_path: Path | None = None) -> int:
    init_db(db_path)
    with db_session(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO scan_runs (status, started_at, total_files, scanned_files)
            VALUES (?, ?, 0, 0)
            """,
            ("running", utc_now_iso()),
        )
        return int(cur.lastrowid)


def execute_scan(
    db_path: Path | None = None,
    roots: Optional[list[tuple[str, Path]]] = None,
    run_id: Optional[int] = None,
) -> int:
    """Perform a strictly read-only recursive scan and run all Pass 1 audit detectors."""
    init_db(db_path)
    active_run_id = run_id if run_id is not None else create_scan_run(db_path)
    scan_roots = roots if roots is not None else parse_configured_roots()

    try:
        discovered = _discover_audio_files(scan_roots)
        total_files = len(discovered)

        with db_session(db_path) as conn:
            conn.execute(
                """
                UPDATE scan_runs
                SET total_files = ?, scanned_files = 0, current_root = ?
                WHERE id = ?
                """,
                (total_files, discovered[0][0] if discovered else None, active_run_id),
            )

        extracted_records: list[dict[str, Any]] = []
        last_root: Optional[str] = None
        for idx, (label, file_path) in enumerate(discovered, start=1):
            record = extract_tags_readonly(file_path, library_root=label)
            extracted_records.append(record)
            if idx % 25 == 0 or idx == total_files or label != last_root:
                last_root = label
                with db_session(db_path) as conn:
                    conn.execute(
                        """
                        UPDATE scan_runs
                        SET scanned_files = ?, current_root = ?
                        WHERE id = ?
                        """,
                        (idx, label, active_run_id),
                    )

        with db_session(db_path) as conn:
            conn.execute("DELETE FROM tracks")
            if extracted_records:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO tracks (
                        scan_run_id, path, library_root, folder_path, format,
                        artist, album_artist, album, title, track_no, disc_no,
                        year, bitrate, mtime, file_size
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            active_run_id,
                            rec["path"],
                            rec["library_root"],
                            rec["folder_path"],
                            rec["format"],
                            rec["artist"],
                            rec["album_artist"],
                            rec["album"],
                            rec["title"],
                            rec["track_no"],
                            rec["disc_no"],
                            rec["year"],
                            rec["bitrate"],
                            rec["mtime"],
                            rec["file_size"],
                        )
                        for rec in extracted_records
                    ],
                )
            run_audit_detectors(conn, active_run_id)
            conn.execute(
                """
                UPDATE scan_runs
                SET status = ?, completed_at = ?, total_files = ?, scanned_files = ?, current_root = NULL
                WHERE id = ?
                """,
                ("completed", utc_now_iso(), total_files, total_files, active_run_id),
            )
    except Exception as exc:
        with db_session(db_path) as conn:
            conn.execute(
                """
                UPDATE scan_runs
                SET status = ?, completed_at = ?, error_message = ?
                WHERE id = ?
                """,
                ("failed", utc_now_iso(), str(exc), active_run_id),
            )
        raise

    return active_run_id
