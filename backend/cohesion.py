from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from .folder_classifier import FolderRole, is_appledouble_or_junk


@dataclass(frozen=True)
class CohesionReport:
    cluster_root_rel_path: str
    role: FolderRole
    status: str  # "cohesive" | "split_risk" | "empty" | "non_cohesive_container"
    track_count: int
    appledouble_ignored_count: int
    distinct_albums: tuple[str, ...] = field(default_factory=tuple)
    distinct_album_artists: tuple[str, ...] = field(default_factory=tuple)
    notes: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class AtomicCohesionValidation:
    valid: bool
    cluster_root_rel_path: str
    expected_track_count: int
    proposed_track_count: int
    errors: tuple[str, ...] = field(default_factory=tuple)


def filter_real_audio_tracks(tracks: Sequence[Mapping[str, Any]]) -> tuple[list[Mapping[str, Any]], int]:
    """Exclude macOS AppleDouble (._*) and OS junk entries from cohesion counting."""
    real: list[Mapping[str, Any]] = []
    ignored = 0
    for track in tracks:
        raw_path = str(track.get("path") or track.get("filename") or "")
        fname = Path(raw_path).name if raw_path else ""
        if is_appledouble_or_junk(fname):
            ignored += 1
            continue
        real.append(track)
    return real, ignored


def resolve_cluster_album_artist(
    track_artists: Sequence[Optional[str]],
    *,
    folder_artist: Optional[str] = None,
) -> Optional[str]:
    """
    Enforce the Attribution Rule:
      - Solo release / partial split (1 distinct track artist): album_artist MUST equal that sole artist.
      - True multi-artist split / compilation (>= 2 distinct artists present): Various Artists
        unless an explicit non-VA folder artist applies to a cohesive artist album with guest features.
    """
    distinct = sorted({a.strip() for a in track_artists if a and a.strip()})
    if len(distinct) == 1:
        return distinct[0]
    if len(distinct) >= 2:
        if folder_artist and folder_artist.strip().lower() not in {"", "various artists", "various", "va"}:
            return folder_artist.strip()
        return "Various Artists"
    return folder_artist.strip() if folder_artist and folder_artist.strip() else None


def evaluate_cluster_cohesion(
    cluster_root_rel_path: str,
    role: FolderRole,
    tracks: Sequence[Mapping[str, Any]],
    *,
    appledouble_count: int = 0,
) -> CohesionReport:
    """Inspect embedded track tags across an ALBUM_ROOT or BOX_SET_ROOT cluster."""
    real_tracks, inline_ignored = filter_real_audio_tracks(tracks)
    total_ignored = appledouble_count + inline_ignored

    if role not in {FolderRole.ALBUM_ROOT, FolderRole.BOX_SET_ROOT}:
        return CohesionReport(
            cluster_root_rel_path=cluster_root_rel_path,
            role=role,
            status="non_cohesive_container",
            track_count=len(real_tracks),
            appledouble_ignored_count=total_ignored,
        )

    if not real_tracks:
        return CohesionReport(
            cluster_root_rel_path=cluster_root_rel_path,
            role=role,
            status="empty",
            track_count=0,
            appledouble_ignored_count=total_ignored,
            notes=("Cluster contains no audio tracks",),
        )

    albums = sorted({(str(t.get("album") or "").strip()) for t in real_tracks if (t.get("album") or "").strip()})
    album_artists = sorted(
        {
            (str(t.get("album_artist") or "").strip())
            for t in real_tracks
            if (t.get("album_artist") or "").strip()
        }
    )
    missing_album = sum(1 for t in real_tracks if not (t.get("album") or "").strip())
    missing_aa = sum(1 for t in real_tracks if not (t.get("album_artist") or "").strip())

    notes: list[str] = []
    if len(albums) > 1:
        notes.append(f"Embedded Album tags split cluster across {len(albums)} values")
    if missing_album > 0:
        notes.append(f"{missing_album} track(s) missing embedded Album tag")
    if len(album_artists) > 1:
        notes.append(f"Embedded Album Artist tags split cluster across {len(album_artists)} values")
    if missing_aa > 0:
        notes.append(f"{missing_aa} track(s) missing embedded Album Artist tag")

    status = "split_risk" if notes else "cohesive"
    return CohesionReport(
        cluster_root_rel_path=cluster_root_rel_path,
        role=role,
        status=status,
        track_count=len(real_tracks),
        appledouble_ignored_count=total_ignored,
        distinct_albums=tuple(albums),
        distinct_album_artists=tuple(album_artists),
        notes=tuple(notes),
    )


def validate_atomic_cluster_proposal(
    cluster_root_rel_path: str,
    role: FolderRole,
    cluster_track_paths: Sequence[str],
    proposed_writes: Sequence[Mapping[str, Any]],
) -> AtomicCohesionValidation:
    """
    Enforce Atomic Album Cohesion for any proposal targeting an ALBUM_ROOT or BOX_SET_ROOT:
      1. Must cover 100% of real (non-AppleDouble) audio tracks in the cluster (no partial splits).
      2. Must write one single non-empty album title across all tracks in the cluster.
      3. Must write one single non-empty album_artist across all tracks in the cluster.
    """
    real_cluster_paths = {
        Path(p).as_posix()
        for p in cluster_track_paths
        if not is_appledouble_or_junk(Path(p).name)
    }
    real_writes = [
        w
        for w in proposed_writes
        if not is_appledouble_or_junk(Path(str(w.get("path") or "")).name)
    ]

    if role not in {FolderRole.ALBUM_ROOT, FolderRole.BOX_SET_ROOT}:
        return AtomicCohesionValidation(
            valid=True,
            cluster_root_rel_path=cluster_root_rel_path,
            expected_track_count=len(real_cluster_paths),
            proposed_track_count=len(real_writes),
        )

    errors: list[str] = []
    proposed_paths = {Path(str(w.get("path") or "")).as_posix() for w in real_writes if w.get("path")}

    missing_tracks = sorted(real_cluster_paths - proposed_paths)
    if missing_tracks:
        errors.append(
            f"Partial-album proposal rejected for '{cluster_root_rel_path}': "
            f"{len(missing_tracks)} of {len(real_cluster_paths)} cluster track(s) omitted"
        )

    proposed_albums = {str(w.get("album") or "").strip() for w in real_writes}
    if "" in proposed_albums:
        errors.append("Atomic cohesion requires a non-empty album on 100% of cluster tracks")
    elif len(proposed_albums) > 1:
        errors.append(
            f"Atomic cohesion violated: proposal writes {len(proposed_albums)} differing album titles"
        )

    proposed_aa = {str(w.get("album_artist") or "").strip() for w in real_writes}
    if "" in proposed_aa:
        errors.append("Atomic cohesion requires a non-empty album_artist on 100% of cluster tracks")
    elif len(proposed_aa) > 1:
        errors.append(
            f"Atomic cohesion violated: proposal writes {len(proposed_aa)} differing album_artist values"
        )

    return AtomicCohesionValidation(
        valid=len(errors) == 0,
        cluster_root_rel_path=cluster_root_rel_path,
        expected_track_count=len(real_cluster_paths),
        proposed_track_count=len(real_writes),
        errors=tuple(errors),
    )
