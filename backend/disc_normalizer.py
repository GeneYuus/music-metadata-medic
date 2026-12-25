from __future__ import annotations

import re
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

from .cohesion import resolve_cluster_album_artist
from .db import db_session, init_db
from .folder_classifier import FolderRole, extract_disc_number, is_appledouble_or_junk

DiscResolutionMode = Literal["TAG_ONLY", "MATERIALIZE_DISCS"]

# Matches flat multi-disc filename prefix like "1-01 Track.flac", "2-14 Song.mp3", "01-03.m4a"
FLAT_DISC_TRACK_RE = re.compile(r"^\s*(\d{1,2})\s*-\s*(\d{1,3})(?=\D|$)")
# Matches simple leading track number like "01 - Track.flac" or "02. Song.mp3"
LEADING_TRACK_RE = re.compile(r"^\s*(\d{1,3})(?=[\s.\-_]|$)")
# Canonical disc folder name: strictly "Disc 1", "Disc 2", ... (no zero-padding, no suffix)
CANONICAL_DISC_NAME_RE = re.compile(r"^Disc [1-9]\d*$")


@dataclass(frozen=True)
class SubfolderRenameProposal:
    folder_id: Optional[int]
    current_rel_path: str
    proposed_rel_path: str
    current_name: str
    canonical_name: str
    disc_no: int
    status: Literal["READY", "COLLISION"] = "READY"
    warning: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "folder_id": self.folder_id,
            "current_rel_path": self.current_rel_path,
            "proposed_rel_path": self.proposed_rel_path,
            "current_name": self.current_name,
            "canonical_name": self.canonical_name,
            "disc_no": self.disc_no,
            "status": self.status,
            "warning": self.warning,
        }


@dataclass(frozen=True)
class TrackNormalizationOp:
    track_id: Optional[int]
    current_path: str
    proposed_path: str
    filename: str
    current_disc_no: Optional[int]
    proposed_disc_no: Optional[int]
    proposed_disc_total: Optional[int]
    current_track_no: Optional[int]
    proposed_track_no: Optional[int]
    current_year: Optional[int]
    proposed_year: Optional[int]
    current_album: Optional[str]
    proposed_album: Optional[str]
    current_album_artist: Optional[str]
    proposed_album_artist: Optional[str]
    move_required: bool = False
    status: Literal["READY", "COLLISION"] = "READY"
    warning: Optional[str] = None
    changed_fields: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "track_id": self.track_id,
            "current_path": self.current_path,
            "proposed_path": self.proposed_path,
            "filename": self.filename,
            "current_disc_no": self.current_disc_no,
            "proposed_disc_no": self.proposed_disc_no,
            "proposed_disc_total": self.proposed_disc_total,
            "current_track_no": self.current_track_no,
            "proposed_track_no": self.proposed_track_no,
            "current_year": self.current_year,
            "proposed_year": self.proposed_year,
            "current_album": self.current_album,
            "proposed_album": self.proposed_album,
            "current_album_artist": self.current_album_artist,
            "proposed_album_artist": self.proposed_album_artist,
            "move_required": self.move_required,
            "status": self.status,
            "warning": self.warning,
            "changed_fields": list(self.changed_fields),
        }


@dataclass(frozen=True)
class DuplicateDiscTrackAlert:
    disc_no: int
    track_no: int
    track_paths: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "disc_no": self.disc_no,
            "track_no": self.track_no,
            "track_paths": list(self.track_paths),
        }


@dataclass(frozen=True)
class ClusterNormalizationPlan:
    cluster_folder_id: Optional[int]
    cluster_rel_path: str
    cluster_abs_path: str
    role: str
    mode: DiscResolutionMode
    is_flat_multi_disc: bool
    disc_total: int
    unified_album: Optional[str]
    unified_album_artist: Optional[str]
    unified_year: Optional[int]
    distinct_years_found: tuple[int, ...]
    year_source: Optional[str]
    subfolder_renames: tuple[SubfolderRenameProposal, ...]
    track_ops: tuple[TrackNormalizationOp, ...]
    duplicate_pairs: tuple[DuplicateDiscTrackAlert, ...]
    collisions: tuple[str, ...]
    empty_legacy_folders_to_remove: tuple[str, ...]
    needs_action: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "cluster_folder_id": self.cluster_folder_id,
            "cluster_rel_path": self.cluster_rel_path,
            "cluster_abs_path": self.cluster_abs_path,
            "role": self.role,
            "mode": self.mode,
            "is_flat_multi_disc": self.is_flat_multi_disc,
            "disc_total": self.disc_total,
            "unified_album": self.unified_album,
            "unified_album_artist": self.unified_album_artist,
            "unified_year": self.unified_year,
            "distinct_years_found": list(self.distinct_years_found),
            "year_source": self.year_source,
            "subfolder_renames": [r.to_dict() for r in self.subfolder_renames],
            "track_ops": [t.to_dict() for t in self.track_ops],
            "duplicate_pairs": [d.to_dict() for d in self.duplicate_pairs],
            "collisions": list(self.collisions),
            "empty_legacy_folders_to_remove": list(self.empty_legacy_folders_to_remove),
            "needs_action": self.needs_action,
        }


def canonical_disc_folder_name(folder_name: str) -> Optional[tuple[str, int]]:
    """
    Parse any legacy disc subfolder name (CD 1, CD01, Disk 2, Disc 03, CD 3 (Bonus),
    Plate A, Side A, Volume 2, Vol. 3) into canonical ('Disc N', N).
    Returns None if folder_name is not a disc subfolder.
    """
    disc_no = extract_disc_number(folder_name)
    if disc_no is None or disc_no <= 0:
        return None
    return f"Disc {disc_no}", disc_no


def is_canonical_disc_name(folder_name: str) -> bool:
    return bool(CANONICAL_DISC_NAME_RE.match(folder_name.strip()))


def infer_disc_and_track_from_filename(filename: str) -> tuple[Optional[int], Optional[int]]:
    """
    Extract (disc_no, track_no) from filenames like '1-01 Intro.flac' or '2-12 Outro.mp3'.
    If no disc-track prefix is present, falls back to (None, leading_track_no).
    """
    name = Path(filename).name
    flat_match = FLAT_DISC_TRACK_RE.match(name)
    if flat_match:
        d_no = int(flat_match.group(1))
        t_no = int(flat_match.group(2))
        return (d_no if d_no > 0 else None, t_no if t_no > 0 else None)

    track_match = LEADING_TRACK_RE.match(name)
    if track_match:
        t_no = int(track_match.group(1))
        return (None, t_no if t_no > 0 else None)

    return (None, None)


def resolve_unified_year(
    parsed_year: Optional[int],
    track_years: Sequence[Optional[int]],
) -> tuple[Optional[int], Optional[str], tuple[int, ...]]:
    """
    Unify divergent year tags within an ALBUM_ROOT or BOX_SET_ROOT:
    prefer folder parsed_year if valid, else modal non-null track year (tie-break: earliest year).
    """
    valid_years = [int(y) for y in track_years if y is not None and 1000 <= int(y) <= 2999]
    distinct_sorted = tuple(sorted(set(valid_years)))

    if parsed_year is not None and 1000 <= int(parsed_year) <= 2999:
        return int(parsed_year), "folder_sovereignty", distinct_sorted

    if not valid_years:
        return None, None, distinct_sorted

    counts = Counter(valid_years)
    # Highest frequency first, tie-break by earliest year
    modal_year = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    return int(modal_year), "modal_track_year", distinct_sorted


def _is_within_root(candidate: Path, root: Path) -> bool:
    try:
        candidate.resolve(strict=False).relative_to(root.resolve(strict=False))
        return True
    except ValueError:
        return False


def check_path_collision(
    src_path: Path,
    dst_path: Path,
    *,
    known_existing_paths: set[str],
    planned_targets: set[str],
    check_filesystem: bool = True,
) -> Optional[str]:
    """
    Zero-overwrite safety check before renaming a folder or moving a file into Disc N.
    Returns a COLLISION warning string if destination already exists or collides with another move.
    """
    src_norm = src_path.as_posix().lower()
    dst_norm = dst_path.as_posix().lower()
    if src_norm == dst_norm:
        return None

    if dst_norm in planned_targets:
        return f"COLLISION: multiple items target '{dst_path.as_posix()}'"

    if dst_norm in known_existing_paths:
        return f"COLLISION: destination '{dst_path.as_posix()}' already exists in library"

    if check_filesystem and dst_path.exists():
        # Guard case-insensitive filesystems (NTFS / macOS) where src and dst refer to same inode
        try:
            if not (src_path.exists() and src_path.samefile(dst_path)):
                return f"COLLISION: destination '{dst_path.as_posix()}' already exists on disk"
        except OSError:
            return f"COLLISION: destination '{dst_path.as_posix()}' already exists on disk"

    return None


def _modal_non_empty(values: Sequence[Optional[str]]) -> Optional[str]:
    cleaned = [str(v).strip() for v in values if v and str(v).strip()]
    if not cleaned:
        return None
    counts = Counter(cleaned)
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))[0][0]


def plan_cluster_disc_normalization(
    cluster_folder: dict[str, Any],
    child_folders: Sequence[dict[str, Any]],
    cluster_tracks: Sequence[dict[str, Any]],
    *,
    mode: DiscResolutionMode = "TAG_ONLY",
    check_filesystem: bool = True,
) -> ClusterNormalizationPlan:
    """
    Compute deterministic disc & box-set normalization plan for a single ALBUM_ROOT or BOX_SET_ROOT.
    Never modifies disk files; performs zero-overwrite collision detection on every proposed rename/move.
    """
    if mode not in ("TAG_ONLY", "MATERIALIZE_DISCS"):
        raise ValueError(f"Unsupported disc normalization mode: {mode}")

    cluster_rel = str(cluster_folder["rel_path"])
    cluster_abs = Path(str(cluster_folder["abs_path"]))
    role = str(cluster_folder["role"])
    folder_id = int(cluster_folder["id"]) if cluster_folder.get("id") is not None else None

    real_tracks = [
        t
        for t in cluster_tracks
        if not is_appledouble_or_junk(str(t.get("filename") or Path(str(t.get("path") or "")).name))
    ]

    # Map folder_id -> folder dict for parent Disc N inference
    folder_by_id: dict[int, dict[str, Any]] = {}
    if folder_id is not None:
        folder_by_id[folder_id] = cluster_folder
    for cf in child_folders:
        if cf.get("id") is not None:
            folder_by_id[int(cf["id"])] = cf

    # 1. Canonical Disc N Subfolder Renames with Zero-Overwrite Collision Guard
    disc_subfolders = [
        cf
        for cf in child_folders
        if str(cf.get("role")) == FolderRole.DISC_SUBFOLDER.value
        or canonical_disc_folder_name(str(cf.get("folder_name") or "")) is not None
    ]

    known_child_abs = {Path(str(cf["abs_path"])).as_posix().lower() for cf in child_folders}
    planned_dir_targets: set[str] = set()
    subfolder_renames: list[SubfolderRenameProposal] = []
    collisions: list[str] = []
    renamed_folder_rel_map: dict[str, str] = {}

    for cf in sorted(disc_subfolders, key=lambda x: str(x["rel_path"]).lower()):
        cf_name = str(cf["folder_name"])
        cf_rel = str(cf["rel_path"])
        cf_abs = Path(str(cf["abs_path"]))
        parsed = canonical_disc_folder_name(cf_name)
        if parsed is None:
            continue
        canon_name, disc_no = parsed
        if cf_name == canon_name:
            planned_dir_targets.add(cf_abs.as_posix().lower())
            continue

        target_abs = cf_abs.parent / canon_name
        parent_rel = cf.get("parent_rel_path")
        target_rel = (
            canon_name
            if not parent_rel or parent_rel == "."
            else f"{parent_rel}/{canon_name}"
        )

        if not _is_within_root(target_abs, cluster_abs):
            warning = f"COLLISION: proposed path '{target_abs.as_posix()}' escapes cluster root"
            collisions.append(warning)
            subfolder_renames.append(
                SubfolderRenameProposal(
                    folder_id=int(cf["id"]) if cf.get("id") is not None else None,
                    current_rel_path=cf_rel,
                    proposed_rel_path=cf_rel,
                    current_name=cf_name,
                    canonical_name=canon_name,
                    disc_no=disc_no,
                    status="COLLISION",
                    warning=warning,
                )
            )
            continue

        collision_msg = check_path_collision(
            cf_abs,
            target_abs,
            known_existing_paths=known_child_abs,
            planned_targets=planned_dir_targets,
            check_filesystem=check_filesystem,
        )
        if collision_msg:
            collisions.append(collision_msg)
            subfolder_renames.append(
                SubfolderRenameProposal(
                    folder_id=int(cf["id"]) if cf.get("id") is not None else None,
                    current_rel_path=cf_rel,
                    proposed_rel_path=cf_rel,
                    current_name=cf_name,
                    canonical_name=canon_name,
                    disc_no=disc_no,
                    status="COLLISION",
                    warning=collision_msg,
                )
            )
        else:
            planned_dir_targets.add(target_abs.as_posix().lower())
            renamed_folder_rel_map[cf_rel] = target_rel
            subfolder_renames.append(
                SubfolderRenameProposal(
                    folder_id=int(cf["id"]) if cf.get("id") is not None else None,
                    current_rel_path=cf_rel,
                    proposed_rel_path=target_rel,
                    current_name=cf_name,
                    canonical_name=canon_name,
                    disc_no=disc_no,
                    status="READY",
                    warning=None,
                )
            )

    # 2. Infer disc_no and track_no per track
    inferred_per_track: list[tuple[dict[str, Any], Optional[int], Optional[int], bool]] = []
    observed_discs: set[int] = set()
    direct_cluster_tracks = 0

    for track in real_tracks:
        fname = str(track.get("filename") or Path(str(track.get("path") or "")).name)
        t_folder_id = track.get("folder_id")
        parent_folder = folder_by_id.get(int(t_folder_id)) if t_folder_id is not None else None
        in_disc_subfolder = bool(
            parent_folder
            and (
                str(parent_folder.get("role")) == FolderRole.DISC_SUBFOLDER.value
                or canonical_disc_folder_name(str(parent_folder.get("folder_name") or "")) is not None
            )
        )
        if not in_disc_subfolder:
            direct_cluster_tracks += 1

        parent_disc_no: Optional[int] = None
        if in_disc_subfolder and parent_folder is not None:
            if parent_folder.get("disc_no") is not None:
                parent_disc_no = int(parent_folder["disc_no"])
            else:
                parsed_parent = canonical_disc_folder_name(str(parent_folder.get("folder_name") or ""))
                parent_disc_no = parsed_parent[1] if parsed_parent else None

        fn_disc, fn_track = infer_disc_and_track_from_filename(fname)
        raw_disc = int(track["disc_no"]) if track.get("disc_no") is not None and int(track["disc_no"]) > 0 else None
        raw_track = int(track["track_no"]) if track.get("track_no") is not None and int(track["track_no"]) > 0 else None

        # Precedence: parent Disc N subfolder > filename prefix N-TT > existing disc_no tag
        resolved_disc = parent_disc_no or fn_disc or raw_disc
        resolved_track = raw_track or fn_track
        if resolved_disc is not None:
            observed_discs.add(resolved_disc)

        inferred_per_track.append((track, resolved_disc, resolved_track, in_disc_subfolder))

    # Flat multi-disc detection: ALBUM_ROOT with >= 2 discs stored flat in cluster directory
    is_flat_multi_disc = (
        role == FolderRole.ALBUM_ROOT.value
        and len(disc_subfolders) == 0
        and direct_cluster_tracks > 0
        and len(observed_discs) >= 2
    )

    disc_total = max(
        len(observed_discs),
        max(observed_discs) if observed_discs else 0,
        len(disc_subfolders),
    )
    if disc_total == 0 and real_tracks:
        disc_total = 1

    # 3. Unified cluster album, album_artist, and year
    unified_year, year_source, distinct_years = resolve_unified_year(
        cluster_folder.get("parsed_year"),
        [t.get("year") for t in real_tracks],
    )
    unified_album = (
        str(cluster_folder["parsed_album"]).strip()
        if cluster_folder.get("parsed_album") and str(cluster_folder["parsed_album"]).strip()
        else _modal_non_empty([t.get("album") for t in real_tracks])
    )
    unified_album_artist = resolve_cluster_album_artist(
        [t.get("artist") for t in real_tracks],
        folder_artist=cluster_folder.get("parsed_artist"),
    ) or _modal_non_empty([t.get("album_artist") for t in real_tracks])

    # 4. Duplicate (disc_no, track_no) detection & track ops (including MATERIALIZE_DISCS moves)
    pair_buckets: dict[tuple[int, int], list[str]] = defaultdict(list)
    known_track_paths = {Path(str(t["path"])).as_posix().lower() for t in real_tracks}
    planned_file_targets: set[str] = set()
    track_ops: list[TrackNormalizationOp] = []
    legacy_dirs_with_moves: set[str] = set()

    for track, resolved_disc, resolved_track, in_disc_subfolder in inferred_per_track:
        effective_disc = resolved_disc if resolved_disc is not None else (1 if disc_total >= 1 else None)
        cur_path = Path(str(track["path"]))
        fname = str(track.get("filename") or cur_path.name)

        if effective_disc is not None and resolved_track is not None:
            pair_buckets[(effective_disc, resolved_track)].append(cur_path.as_posix())

        proposed_path = cur_path
        move_required = False
        op_status: Literal["READY", "COLLISION"] = "READY"
        op_warning: Optional[str] = None

        if mode == "MATERIALIZE_DISCS" and is_flat_multi_disc and effective_disc is not None:
            disc_dir_name = f"Disc {effective_disc}"
            candidate_dst = cluster_abs / disc_dir_name / fname
            if not _is_within_root(candidate_dst, cluster_abs):
                op_status = "COLLISION"
                op_warning = f"COLLISION: target '{candidate_dst.as_posix()}' escapes cluster root"
                collisions.append(op_warning)
            else:
                collision_msg = check_path_collision(
                    cur_path,
                    candidate_dst,
                    known_existing_paths=known_track_paths,
                    planned_targets=planned_file_targets,
                    check_filesystem=check_filesystem,
                )
                if collision_msg:
                    op_status = "COLLISION"
                    op_warning = collision_msg
                    collisions.append(collision_msg)
                else:
                    proposed_path = candidate_dst
                    move_required = candidate_dst.as_posix() != cur_path.as_posix()
                    planned_file_targets.add(candidate_dst.as_posix().lower())
        elif in_disc_subfolder:
            # If parent subfolder has a READY rename, reflect updated path cleanly
            t_fid = track.get("folder_id")
            p_folder = folder_by_id.get(int(t_fid)) if t_fid is not None else None
            if p_folder is not None:
                p_rel = str(p_folder["rel_path"])
                if p_rel in renamed_folder_rel_map:
                    canon_parent = Path(str(p_folder["abs_path"])).parent / Path(renamed_folder_rel_map[p_rel]).name
                    candidate_dst = canon_parent / fname
                    collision_msg = check_path_collision(
                        cur_path,
                        candidate_dst,
                        known_existing_paths=known_track_paths,
                        planned_targets=planned_file_targets,
                        check_filesystem=check_filesystem,
                    )
                    if collision_msg:
                        op_status = "COLLISION"
                        op_warning = collision_msg
                        collisions.append(collision_msg)
                    else:
                        proposed_path = candidate_dst
                        move_required = True
                        planned_file_targets.add(candidate_dst.as_posix().lower())
                        legacy_dirs_with_moves.add(p_rel)

        changed_fields: list[str] = []
        if effective_disc != track.get("disc_no"):
            changed_fields.append("disc_no")
        if disc_total >= 2:
            changed_fields.append("disc_total")
        if resolved_track != track.get("track_no"):
            changed_fields.append("track_no")
        if unified_year is not None and unified_year != track.get("year"):
            changed_fields.append("year")
        if unified_album and unified_album != (track.get("album") or "").strip():
            changed_fields.append("album")
        if unified_album_artist and unified_album_artist != (track.get("album_artist") or "").strip():
            changed_fields.append("album_artist")
        if move_required:
            changed_fields.append("path")

        track_ops.append(
            TrackNormalizationOp(
                track_id=int(track["id"]) if track.get("id") is not None else None,
                current_path=cur_path.as_posix(),
                proposed_path=proposed_path.as_posix(),
                filename=fname,
                current_disc_no=track.get("disc_no"),
                proposed_disc_no=effective_disc,
                proposed_disc_total=disc_total if disc_total >= 1 else None,
                current_track_no=track.get("track_no"),
                proposed_track_no=resolved_track,
                current_year=track.get("year"),
                proposed_year=unified_year,
                current_album=track.get("album"),
                proposed_album=unified_album,
                current_album_artist=track.get("album_artist"),
                proposed_album_artist=unified_album_artist,
                move_required=move_required,
                status=op_status,
                warning=op_warning,
                changed_fields=tuple(changed_fields),
            )
        )

    duplicate_pairs = tuple(
        DuplicateDiscTrackAlert(
            disc_no=d_no,
            track_no=t_no,
            track_paths=tuple(sorted(paths)),
        )
        for (d_no, t_no), paths in sorted(pair_buckets.items())
        if len(paths) > 1
    )

    has_year_divergence = len(distinct_years) > 1 or (
        unified_year is not None
        and any(t.get("year") != unified_year for t in real_tracks)
    )
    has_track_changes = any(
        op.changed_fields and set(op.changed_fields) != {"disc_total"}
        for op in track_ops
    ) or (disc_total >= 2 and is_flat_multi_disc)

    needs_action = bool(
        subfolder_renames
        or duplicate_pairs
        or collisions
        or has_year_divergence
        or has_track_changes
    )

    return ClusterNormalizationPlan(
        cluster_folder_id=folder_id,
        cluster_rel_path=cluster_rel,
        cluster_abs_path=cluster_abs.as_posix(),
        role=role,
        mode=mode,
        is_flat_multi_disc=is_flat_multi_disc,
        disc_total=disc_total,
        unified_album=unified_album,
        unified_album_artist=unified_album_artist,
        unified_year=unified_year,
        distinct_years_found=distinct_years,
        year_source=year_source,
        subfolder_renames=tuple(subfolder_renames),
        track_ops=tuple(track_ops),
        duplicate_pairs=duplicate_pairs,
        collisions=tuple(collisions),
        empty_legacy_folders_to_remove=tuple(sorted(legacy_dirs_with_moves)),
        needs_action=needs_action,
    )


def build_disc_normalization_preview(
    *,
    db_path: Optional[Path] = None,
    mode: DiscResolutionMode = "TAG_ONLY",
    only_actionable: bool = True,
    check_filesystem: bool = True,
) -> dict[str, Any]:
    """
    Build a read-only Disc & Box-Set Normalization preview across all ALBUM_ROOT and
    BOX_SET_ROOT clusters indexed in SQLite. Never mutates files on disk.
    """
    if mode not in ("TAG_ONLY", "MATERIALIZE_DISCS"):
        raise ValueError(f"Invalid mode '{mode}'. Expected 'TAG_ONLY' or 'MATERIALIZE_DISCS'.")

    init_db(db_path)
    with db_session(db_path) as conn:
        return build_disc_normalization_preview_from_conn(
            conn,
            mode=mode,
            only_actionable=only_actionable,
            check_filesystem=check_filesystem,
        )


def build_disc_normalization_preview_from_conn(
    conn: sqlite3.Connection,
    *,
    mode: DiscResolutionMode = "TAG_ONLY",
    only_actionable: bool = True,
    check_filesystem: bool = True,
) -> dict[str, Any]:
    folder_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM music_folders ORDER BY rel_path ASC"
        ).fetchall()
    ]
    track_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM music_tracks ORDER BY rel_path ASC"
        ).fetchall()
    ]

    children_by_parent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in folder_rows:
        parent = f.get("parent_rel_path")
        if parent is not None:
            children_by_parent[str(parent)].append(f)

    tracks_by_cluster: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in track_rows:
        c_root = t.get("cluster_root_rel_path")
        if c_root:
            tracks_by_cluster[str(c_root)].append(t)

    plans: list[ClusterNormalizationPlan] = []
    for f in folder_rows:
        if str(f["role"]) not in {FolderRole.ALBUM_ROOT.value, FolderRole.BOX_SET_ROOT.value}:
            continue
        rel = str(f["rel_path"])
        plan = plan_cluster_disc_normalization(
            f,
            children_by_parent.get(rel, []),
            tracks_by_cluster.get(rel, []),
            mode=mode,
            check_filesystem=check_filesystem,
        )
        if not only_actionable or plan.needs_action:
            plans.append(plan)

    plans.sort(
        key=lambda p: (
            0 if p.collisions else 1,
            0 if p.duplicate_pairs else 1,
            0 if p.subfolder_renames else 1,
            0 if p.is_flat_multi_disc else 1,
            p.cluster_rel_path.lower(),
        )
    )

    summary = {
        "mode": mode,
        "relocate_files": mode == "MATERIALIZE_DISCS",
        "clusters_analyzed": sum(
            1
            for f in folder_rows
            if str(f["role"]) in {FolderRole.ALBUM_ROOT.value, FolderRole.BOX_SET_ROOT.value}
        ),
        "actionable_clusters": sum(1 for p in plans if p.needs_action),
        "legacy_disc_renames": sum(len(p.subfolder_renames) for p in plans),
        "flat_multi_disc_clusters": sum(1 for p in plans if p.is_flat_multi_disc),
        "duplicate_pair_clusters": sum(1 for p in plans if p.duplicate_pairs),
        "year_divergence_clusters": sum(1 for p in plans if len(p.distinct_years_found) > 1),
        "collision_warnings": sum(len(p.collisions) for p in plans),
    }

    return {
        "summary": summary,
        "items": [p.to_dict() for p in plans],
        "total": len(plans),
    }
