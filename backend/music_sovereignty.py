from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .cohesion import evaluate_cluster_cohesion
from .config import get_settings
from .db import db_session, db_write_session, init_db
from .folder_classifier import ClassifiedFolder, FolderRole, classify_music_tree
from .folder_parser import ParsedFolderMeta, parse_folder_metadata
from .scanner import extract_tags_readonly


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def scan_music_sovereignty(
    *,
    db_path: Optional[Path] = None,
    music_root: Optional[Path] = None,
) -> dict[str, Any]:
    """
    Walk MUSIC_ROOT read-only, classify every directory into FolderRole, parse Folder-Name
    Sovereignty metadata, evaluate Atomic Album Cohesion, and persist into music_folders
    + music_tracks inside a BEGIN IMMEDIATE WAL transaction.
    """
    init_db(db_path)
    root = music_root if music_root is not None else get_settings().music_root
    scanned_at = _utc_now_iso()

    classified = classify_music_tree(root)
    by_rel: dict[str, ClassifiedFolder] = {f.rel_path: f for f in classified}
    parsed_by_rel: dict[str, ParsedFolderMeta] = {}

    # Top-down metadata parsing so DISC_SUBFOLDER & nested albums inherit parent context
    for folder in classified:
        parent = by_rel.get(folder.parent_rel_path) if folder.parent_rel_path else None
        parent_role = parent.role if parent else None
        parent_meta = parsed_by_rel.get(parent.rel_path) if parent else None
        parsed_by_rel[folder.rel_path] = parse_folder_metadata(
            Path(folder.rel_path),
            folder.role,
            parent_role=parent_role,
            parent_meta=parent_meta,
        )

    # Extract embedded tags read-only for all real audio tracks (skipping AppleDouble)
    tracks_by_folder: dict[str, list[dict[str, Any]]] = defaultdict(list)
    tracks_by_cluster: dict[str, list[dict[str, Any]]] = defaultdict(list)
    root_resolved = root.resolve() if root.exists() else root

    total_tracks = 0
    total_appledouble = 0
    for folder in classified:
        total_appledouble += len(folder.appledouble_files)
        for audio_file in folder.direct_audio_files:
            rec = extract_tags_readonly(audio_file, library_root="music")
            try:
                rel_file = audio_file.resolve().relative_to(root_resolved).as_posix()
            except (OSError, ValueError):
                rel_file = audio_file.name
            rec["rel_path"] = rel_file
            rec["filename"] = audio_file.name
            rec["folder_rel_path"] = folder.rel_path
            rec["cluster_root_rel_path"] = folder.cluster_root_rel_path
            tracks_by_folder[folder.rel_path].append(rec)
            if folder.cluster_root_rel_path:
                tracks_by_cluster[folder.cluster_root_rel_path].append(rec)
            total_tracks += 1

    # Evaluate atomic album cohesion for every ALBUM_ROOT / BOX_SET_ROOT cluster
    cohesion_by_rel: dict[str, tuple[str, list[str]]] = {}
    for folder in classified:
        if folder.role in {FolderRole.ALBUM_ROOT, FolderRole.BOX_SET_ROOT}:
            cluster_tracks = tracks_by_cluster.get(folder.rel_path, [])
            cluster_appledouble = len(folder.appledouble_files) + sum(
                len(by_rel[c].appledouble_files)
                for c in folder.child_rel_paths
                if c in by_rel and by_rel[c].role == FolderRole.DISC_SUBFOLDER
            )
            report = evaluate_cluster_cohesion(
                folder.rel_path,
                folder.role,
                cluster_tracks,
                appledouble_count=cluster_appledouble,
            )
            cohesion_by_rel[folder.rel_path] = (report.status, list(report.notes))
        elif folder.role == FolderRole.DISC_SUBFOLDER and folder.cluster_root_rel_path:
            parent_status, parent_notes = cohesion_by_rel.get(
                folder.cluster_root_rel_path, ("cohesive", [])
            )
            cohesion_by_rel[folder.rel_path] = (parent_status, parent_notes)
        else:
            cohesion_by_rel[folder.rel_path] = ("non_cohesive_container", [])

    role_counts: dict[str, int] = defaultdict(int)
    with db_write_session(db_path) as conn:
        # Snapshot dismissed findings so ON DELETE CASCADE on music_folders never loses user dismissals
        dismissed_rows = conn.execute(
            """
            SELECT fingerprint, finding_type, detector_code, severity, summary,
                   details_json, proposed_diff_json, status, created_at,
                   resolved_at, dismissed_reason, dismissed_at
            FROM music_audit_findings
            WHERE status = 'dismissed' AND fingerprint IS NOT NULL
            """
        ).fetchall()

        conn.execute("DELETE FROM music_tracks")
        conn.execute("DELETE FROM music_folders")

        folder_id_by_rel: dict[str, int] = {}
        for folder in classified:
            meta = parsed_by_rel[folder.rel_path]
            cohesion_status, cohesion_notes = cohesion_by_rel.get(
                folder.rel_path, ("non_cohesive_container", [])
            )
            role_counts[folder.role.value] += 1
            appledouble_names = sorted(
                p.name for p in folder.appledouble_files if p.name.startswith("._")
            )
            cur = conn.execute(
                """
                INSERT INTO music_folders (
                    rel_path, abs_path, folder_name, parent_rel_path, cluster_root_rel_path,
                    role, parsed_artist, parsed_album, parsed_year, catalog_id, disc_no,
                    direct_track_count, total_track_count, disc_count, appledouble_count,
                    appledouble_files_json, cohesion_status, cohesion_notes_json, scanned_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    folder.rel_path,
                    folder.abs_path.as_posix(),
                    folder.folder_name,
                    folder.parent_rel_path,
                    folder.cluster_root_rel_path,
                    folder.role.value,
                    meta.artist,
                    meta.album,
                    meta.year,
                    meta.catalog_id,
                    folder.disc_no if folder.disc_no is not None else meta.disc_no,
                    len(folder.direct_audio_files),
                    folder.total_track_count,
                    folder.disc_count,
                    len(folder.appledouble_files),
                    json.dumps(appledouble_names),
                    cohesion_status,
                    json.dumps(cohesion_notes),
                    scanned_at,
                ),
            )
            folder_id_by_rel[folder.rel_path] = int(cur.lastrowid)

        track_rows: list[tuple[Any, ...]] = []
        for rel_path, recs in tracks_by_folder.items():
            fid = folder_id_by_rel[rel_path]
            for rec in recs:
                track_rows.append(
                    (
                        fid,
                        rec["cluster_root_rel_path"],
                        rec["path"],
                        rec["rel_path"],
                        rec["filename"],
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
                        rec.get("header_error"),
                        scanned_at,
                    )
                )

        if track_rows:
            conn.executemany(
                """
                INSERT OR REPLACE INTO music_tracks (
                    folder_id, cluster_root_rel_path, path, rel_path, filename, format,
                    artist, album_artist, album, title, track_no, disc_no, year,
                    bitrate, mtime, file_size, header_error, scanned_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                track_rows,
            )

        if dismissed_rows:
            conn.executemany(
                """
                INSERT OR IGNORE INTO music_audit_findings (
                    folder_id, track_id, fingerprint, finding_type, detector_code,
                    severity, summary, details_json, proposed_diff_json, status,
                    created_at, resolved_at, dismissed_reason, dismissed_at
                ) VALUES (NULL, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        r["fingerprint"],
                        r["finding_type"],
                        r["detector_code"],
                        r["severity"],
                        r["summary"],
                        r["details_json"],
                        r["proposed_diff_json"],
                        r["status"],
                        r["created_at"],
                        r["resolved_at"],
                        r["dismissed_reason"],
                        r["dismissed_at"],
                    )
                    for r in dismissed_rows
                ],
            )

    return {
        "status": "completed",
        "music_root": root.as_posix(),
        "root_exists": root.exists() and root.is_dir(),
        "folders_scanned": len(classified),
        "tracks_indexed": total_tracks,
        "appledouble_ignored": total_appledouble,
        "role_counts": dict(role_counts),
        "scanned_at": scanned_at,
    }


def list_music_folders(
    *,
    db_path: Optional[Path] = None,
    role: Optional[str] = None,
    q: str = "",
) -> dict[str, Any]:
    """Query classified music_folders from SQLite with optional role and search filters."""
    init_db(db_path)
    with db_session(db_path) as conn:
        all_rows = conn.execute(
            "SELECT * FROM music_folders ORDER BY CASE WHEN rel_path = '.' THEN 0 ELSE 1 END, rel_path ASC"
        ).fetchall()

    role_counts: dict[str, int] = defaultdict(int)
    for r in all_rows:
        role_counts[str(r["role"])] += 1

    role_filter = role.strip().upper() if role and role.strip() else None
    q_norm = q.strip().lower()

    items: list[dict[str, Any]] = []
    for r in all_rows:
        r_role = str(r["role"])
        if role_filter and role_filter != "ALL" and r_role != role_filter:
            continue
        if q_norm:
            haystack = " ".join(
                str(v or "")
                for v in (
                    r["rel_path"],
                    r["folder_name"],
                    r["parsed_artist"],
                    r["parsed_album"],
                    r["catalog_id"],
                )
            ).lower()
            if q_norm not in haystack:
                continue

        items.append(
            {
                "id": int(r["id"]),
                "rel_path": str(r["rel_path"]),
                "abs_path": str(r["abs_path"]),
                "folder_name": str(r["folder_name"]),
                "parent_rel_path": r["parent_rel_path"],
                "cluster_root_rel_path": r["cluster_root_rel_path"],
                "role": r_role,
                "parsed_artist": r["parsed_artist"],
                "parsed_album": r["parsed_album"],
                "parsed_year": r["parsed_year"],
                "catalog_id": r["catalog_id"],
                "disc_no": r["disc_no"],
                "direct_track_count": int(r["direct_track_count"]),
                "total_track_count": int(r["total_track_count"]),
                "disc_count": int(r["disc_count"]),
                "appledouble_count": int(r["appledouble_count"]),
                "cohesion_status": str(r["cohesion_status"]),
                "cohesion_notes": json.loads(r["cohesion_notes_json"] or "[]"),
                "scanned_at": str(r["scanned_at"]),
            }
        )

    return {
        "items": items,
        "total": len(items),
        "role_filter": role_filter or "ALL",
        "query": q,
        "role_counts": dict(role_counts),
    }
