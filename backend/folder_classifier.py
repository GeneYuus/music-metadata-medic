from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional


class FolderRole(str, Enum):
    ROOT_CONTAINER = "ROOT_CONTAINER"
    ARTIST_CONTAINER = "ARTIST_CONTAINER"
    BOX_SET_ROOT = "BOX_SET_ROOT"
    DISC_SUBFOLDER = "DISC_SUBFOLDER"
    ALBUM_ROOT = "ALBUM_ROOT"
    DUMP_OR_SINGLES_CONTAINER = "DUMP_OR_SINGLES_CONTAINER"


AUDIO_EXTENSIONS: frozenset[str] = frozenset(
    {".flac", ".mp3", ".m4a", ".aac", ".ogg", ".wma", ".dsf", ".wav", ".aiff", ".alac"}
)

IGNORED_SYSTEM_FILES: frozenset[str] = frozenset(
    {".ds_store", "thumbs.db", "desktop.ini"}
)

# Matches Disc 1, CD 2, Disk 03, Volume 4, Vol. 2, Plate A, Side B
DISC_SUBFOLDER_RE = re.compile(
    r"^(?:Disc|CD|Disk|Volume|Vol\.?|Plate|Side)\s*(\d+|[A-Z])(?:\b|[\s\-_.:])",
    re.IGNORECASE,
)

BOX_SET_MARKER_RE = re.compile(
    r"\b(?:complete\b.*\brecordings|box\s*set|anthology|complete\s+(?:albums|works|studio|sessions|collection))\b",
    re.IGNORECASE,
)

DUMP_CONTAINER_RE = re.compile(
    r"(?:^|[\s\-_(/])(?:singles|randoms|loose|unsorted|og\s*files|bounced|demos)(?:$|[\s\-_)/])",
    re.IGNORECASE,
)

_FILENAME_CAT_PREFIX_RE = re.compile(
    r"^(?:[\(\[]\s*([A-Z]{2,6}\s*\d+[A-Z]?)\s*[\)\]]|HDTT(\d+))\s*[-–—]?\s*",
    re.IGNORECASE,
)
_FILENAME_TRACK_NUM_RE = re.compile(r"^\s*(?:\d{1,2}[\s.\-_]+)+")


def is_appledouble_or_junk(filename: str) -> bool:
    """Return True for macOS AppleDouble resource forks (._*) and OS metadata junk."""
    if not filename:
        return True
    if filename.startswith("._"):
        return True
    return filename.lower() in IGNORED_SYSTEM_FILES


def is_supported_audio_file(path: Path) -> bool:
    """Return True if path is a real audio file (strictly excluding AppleDouble ._* files)."""
    if is_appledouble_or_junk(path.name):
        return False
    return path.suffix.lower() in AUDIO_EXTENSIONS


def extract_disc_number(folder_name: str) -> Optional[int]:
    """Parse canonical 1-based disc number from a disc/CD/plate/side subfolder name."""
    # MM_QUIRK_PATCH_V1
    cleaned = folder_name.strip()
    if re.match(r"^bonus(?:\s+disc)?$", cleaned, re.I):
        return 99
    match = DISC_SUBFOLDER_RE.match(cleaned)
    if not match:
        return None
    token = match.group(1).upper()
    if token.isdigit():
        num = int(token)
        return num if num > 0 else None
    if len(token) == 1 and "A" <= token <= "Z":
        return (ord(token) - ord("A")) + 1
    return None


def is_disc_subfolder_name(folder_name: str) -> bool:
    return extract_disc_number(folder_name) is not None


def is_box_set_marker(folder_name: str) -> bool:
    return bool(BOX_SET_MARKER_RE.search(folder_name.strip()))


def is_dump_folder_name(folder_name: str) -> bool:
    # MM_QUIRK_PATCH_V1
    cleaned = folder_name.strip()
    if re.match(r"^(?:audio files|stems?|bounces?|artist folders|sb archive|(?:19|20)\d{2}|.*\(stems\).*)$", cleaned, re.I):
        return True
    return bool(DUMP_CONTAINER_RE.search(cleaned))


def _extract_loose_file_signature(filename: str) -> Optional[str]:
    """Extract an artist or catalog-prefix signature from a loose audio filename for dump detection."""
    stem = Path(filename).stem.strip()
    if not stem:
        return None
    cat_match = _FILENAME_CAT_PREFIX_RE.match(stem)
    if cat_match:
        cat_token = (cat_match.group(1) or f"HDTT{cat_match.group(2)}").upper().replace(" ", "")
        return f"cat:{cat_token}"
    normalized = stem.replace("\u2013", "-").replace("\u2014", "-")
    normalized = _FILENAME_TRACK_NUM_RE.sub("", normalized).strip()
    if " - " in normalized:
        lead = normalized.split(" - ", 1)[0].strip().lower()
        if lead and not lead.isdigit():
            return f"artist:{lead}"
    return None


def is_loose_heterogeneous_dump(audio_filenames: list[str]) -> bool:
    """
    Detect dump/singles containers by content:
    >= 5 loose audio files with >= 4 distinct unrelated artist prefixes or catalog IDs.
    """
    if len(audio_filenames) < 5:
        return False
    signatures = {
        sig
        for name in audio_filenames
        if (sig := _extract_loose_file_signature(name)) is not None
    }
    return len(signatures) >= 4


@dataclass
class ClassifiedFolder:
    rel_path: str
    abs_path: Path
    folder_name: str
    parent_rel_path: Optional[str]
    role: FolderRole
    cluster_root_rel_path: Optional[str] = None
    disc_no: Optional[int] = None
    direct_audio_files: list[Path] = field(default_factory=list)
    appledouble_files: list[Path] = field(default_factory=list)
    child_rel_paths: list[str] = field(default_factory=list)
    total_track_count: int = 0
    disc_count: int = 0


def classify_single_folder_role(
    folder_name: str,
    *,
    is_root: bool = False,
    direct_audio_filenames: Optional[list[str]] = None,
    child_roles: Optional[list[FolderRole]] = None,
) -> FolderRole:
    """Pure deterministic FolderRole classifier for a single directory given its children."""
    audio_names = direct_audio_filenames or []
    children = child_roles or []

    if is_root:
        return FolderRole.ROOT_CONTAINER

    if is_disc_subfolder_name(folder_name):
        return FolderRole.DISC_SUBFOLDER

    if is_dump_folder_name(folder_name) or is_loose_heterogeneous_dump(audio_names):
        return FolderRole.DUMP_OR_SINGLES_CONTAINER

    disc_child_count = sum(1 for r in children if r == FolderRole.DISC_SUBFOLDER)
    if disc_child_count >= 2 or is_box_set_marker(folder_name):
        return FolderRole.BOX_SET_ROOT

    has_album_or_box_children = any(
        r in {FolderRole.ALBUM_ROOT, FolderRole.BOX_SET_ROOT} for r in children
    )
    if has_album_or_box_children and len(audio_names) < 5:
        return FolderRole.ARTIST_CONTAINER

    if audio_names or disc_child_count == 1:
        return FolderRole.ALBUM_ROOT

    if children:
        return FolderRole.ARTIST_CONTAINER

    return FolderRole.ALBUM_ROOT


def classify_music_tree(music_root: Path) -> list[ClassifiedFolder]:
    """
    Walk music_root read-only (never following symlinks outside root) and classify every
    directory deterministically into FolderRole before any metadata proposal runs.
    """
    if not music_root.exists() or not music_root.is_dir():
        return []

    root_resolved = music_root.resolve()
    raw_dirs: dict[str, dict] = {}

    for dirpath, dirnames, filenames in os.walk(root_resolved, followlinks=False):
        current = Path(dirpath)
        try:
            resolved_dir = current.resolve()
            rel = resolved_dir.relative_to(root_resolved)
        except (OSError, ValueError):
            dirnames[:] = []
            continue

        # Sort deterministically and ignore hidden system directories like .git/@eaDir
        dirnames[:] = sorted(
            d for d in dirnames if not d.startswith(".") and d != "@eaDir"
        )

        rel_str = "." if str(rel) == "." else rel.as_posix()
        parent_rel: Optional[str] = None
        if rel_str != ".":
            parent_p = rel.parent.as_posix()
            parent_rel = "." if parent_p == "." else parent_p

        direct_audio: list[Path] = []
        appledouble: list[Path] = []
        for fname in sorted(filenames):
            candidate = resolved_dir / fname
            if is_appledouble_or_junk(fname):
                appledouble.append(candidate)
                continue
            if is_supported_audio_file(candidate):
                try:
                    resolved_file = candidate.resolve()
                    resolved_file.relative_to(root_resolved)
                    direct_audio.append(resolved_file)
                except (OSError, ValueError):
                    continue

        child_rels: list[str] = []
        for d in dirnames:
            c_rel = d if rel_str == "." else f"{rel_str}/{d}"
            child_rels.append(c_rel)

        raw_dirs[rel_str] = {
            "rel_path": rel_str,
            "abs_path": resolved_dir,
            "folder_name": resolved_dir.name,
            "parent_rel_path": parent_rel,
            "direct_audio": direct_audio,
            "appledouble": appledouble,
            "child_rel_paths": child_rels,
        }

    # Classify bottom-up (deepest paths first) so parent roles know child roles accurately
    ordered_bottom_up = sorted(
        raw_dirs.keys(),
        key=lambda p: (0 if p == "." else len(p.split("/")), p),
        reverse=True,
    )

    classified_map: dict[str, ClassifiedFolder] = {}
    for rel_str in ordered_bottom_up:
        info = raw_dirs[rel_str]
        child_objs = [
            classified_map[c] for c in info["child_rel_paths"] if c in classified_map
        ]
        child_roles = [c.role for c in child_objs]

        role = classify_single_folder_role(
            info["folder_name"],
            is_root=(rel_str == "."),
            direct_audio_filenames=[p.name for p in info["direct_audio"]],
            child_roles=child_roles,
        )

        disc_no = extract_disc_number(info["folder_name"]) if role == FolderRole.DISC_SUBFOLDER else None
        disc_count = sum(1 for c in child_objs if c.role == FolderRole.DISC_SUBFOLDER)
        total_tracks = len(info["direct_audio"]) + sum(c.total_track_count for c in child_objs)

        classified_map[rel_str] = ClassifiedFolder(
            rel_path=rel_str,
            abs_path=info["abs_path"],
            folder_name=info["folder_name"],
            parent_rel_path=info["parent_rel_path"],
            role=role,
            disc_no=disc_no,
            direct_audio_files=info["direct_audio"],
            appledouble_files=info["appledouble"],
            child_rel_paths=info["child_rel_paths"],
            total_track_count=total_tracks,
            disc_count=disc_count,
        )

    # Top-down pass: assign unified cluster_root_rel_path
    ordered_top_down = sorted(
        classified_map.keys(),
        key=lambda p: (0 if p == "." else len(p.split("/")), p),
    )
    for rel_str in ordered_top_down:
        node = classified_map[rel_str]
        if node.role in {FolderRole.BOX_SET_ROOT, FolderRole.ALBUM_ROOT}:
            node.cluster_root_rel_path = node.rel_path
        elif node.role == FolderRole.DISC_SUBFOLDER and node.parent_rel_path:
            parent = classified_map.get(node.parent_rel_path)
            if parent and parent.cluster_root_rel_path:
                node.cluster_root_rel_path = parent.cluster_root_rel_path
            elif parent:
                node.cluster_root_rel_path = parent.rel_path
        else:
            node.cluster_root_rel_path = None

    return [classified_map[p] for p in ordered_top_down]
