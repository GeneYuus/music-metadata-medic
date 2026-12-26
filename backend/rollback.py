from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

try:
    from .artwork import (
        get_rollback_art_dir,
        inspect_embedded_artwork,
        optimize_embedded_artwork,
        restore_embedded_artwork,
    )
except ImportError:  # pragma: no cover - stdlib-only environment fallback
    get_rollback_art_dir = None  # type: ignore[assignment]
    inspect_embedded_artwork = None  # type: ignore[assignment]
    optimize_embedded_artwork = None  # type: ignore[assignment]
    restore_embedded_artwork = None  # type: ignore[assignment]

from .config import get_settings
from .db import chunk_ids, db_session, db_write_session, init_db

try:
    from .models import (
        ExecutionBatchListResponse,
        ExecutionBatchRecord,
        ExecutionPreflightResponse,
        PreflightProposalSummary,
        RollbackBatchResponse,
        RollbackItemRecord,
    )
except ImportError:  # pragma: no cover - stdlib-only environment fallback
    ExecutionBatchListResponse = None  # type: ignore[assignment]
    ExecutionBatchRecord = None  # type: ignore[assignment]
    ExecutionPreflightResponse = None  # type: ignore[assignment]
    PreflightProposalSummary = None  # type: ignore[assignment]
    RollbackBatchResponse = None  # type: ignore[assignment]
    RollbackItemRecord = None  # type: ignore[assignment]

from .music_writer import (
    is_appledouble_path,
    read_audio_tags_snapshot,
    restore_audio_tags_snapshot,
    write_audio_tags as safe_write_audio_tags,
)
from .scanner import extract_tags_readonly, parse_configured_roots
from .sync import increment_control4_dirty, trigger_jellyfin_refresh
from .writer import (
    compute_safe_canonical_path,
    ensure_within_roots,
    find_matching_control4_track,
    get_allowed_root_paths,
    is_mount_writable,
    move_file_atomic,
    prune_empty_directories,
    relocate_album_sidecars,
    snapshot_audio_file,
    write_audio_tags,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _root_map(roots: Optional[list[tuple[str, Path]]] = None) -> dict[str, Path]:
    configured = roots if roots is not None else parse_configured_roots()
    return {label: path_obj for label, path_obj in configured}


def _row_to_rollback_item(row: sqlite3.Row) -> RollbackItemRecord:
    return RollbackItemRecord(
        id=int(row["id"]),
        batch_id=int(row["batch_id"]),
        proposal_id=row["proposal_id"],
        proposal_item_id=row["proposal_item_id"],
        library_root=str(row["library_root"]),
        is_control4_mirror=bool(row["is_control4_mirror"]),
        original_path=str(row["original_path"]),
        new_path=str(row["new_path"]),
        original_tags=json.loads(row["original_tags_json"] or "{}"),
        applied_tags=json.loads(row["applied_tags_json"] or "{}"),
        artwork_backup_path=row["artwork_backup_path"],
        artwork_original_mime=row["artwork_original_mime"],
        artwork_original_bytes=int(row["artwork_original_bytes"] or 0),
        artwork_new_bytes=int(row["artwork_new_bytes"] or 0),
        sidecar_moves=json.loads(row["sidecar_moves_json"] or "[]"),
        status=row["status"],
        error_message=row["error_message"],
        executed_at=str(row["executed_at"]),
        rolled_back_at=row["rolled_back_at"],
    )


def _row_to_batch(
    row: sqlite3.Row,
    items: Optional[list[RollbackItemRecord]] = None,
) -> ExecutionBatchRecord:
    return ExecutionBatchRecord(
        id=int(row["id"]),
        status=row["status"],
        started_at=str(row["started_at"]),
        completed_at=row["completed_at"],
        rolled_back_at=row["rolled_back_at"],
        optimize_artwork=bool(row["optimize_artwork"]),
        mirror_control4=bool(row["mirror_control4"]),
        relocate_files=bool(row["relocate_files"]),
        total_items=int(row["total_items"]),
        succeeded_items=int(row["succeeded_items"]),
        failed_items=int(row["failed_items"]),
        artwork_optimized_count=int(row["artwork_optimized_count"]),
        artwork_bytes_saved=int(row["artwork_bytes_saved"]),
        mirrored_items_count=int(row["mirrored_items_count"]),
        proposal_ids=[int(x) for x in json.loads(row["proposal_ids_json"] or "[]")],
        error_message=row["error_message"],
        items=items if items is not None else [],
    )


def _load_latest_control4_tracks(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    run_row = conn.execute(
        "SELECT id FROM scan_runs WHERE status = 'completed' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not run_row:
        return []
    rows = conn.execute(
        """
        SELECT id, path, library_root, folder_path, format, artist, album_artist,
               album, title, track_no, disc_no, year
        FROM tracks
        WHERE scan_run_id = ? AND library_root = 'control4'
        """,
        (int(run_row["id"]),),
    ).fetchall()
    return [dict(r) for r in rows]


def _select_ready_proposals(
    conn: sqlite3.Connection,
    proposal_ids: Optional[list[int]] = None,
) -> list[sqlite3.Row]:
    if proposal_ids:
        placeholders = ",".join("?" for _ in proposal_ids)
        return conn.execute(
            f"""
            SELECT * FROM proposals
            WHERE status IN ('approved', 'edited') AND id IN ({placeholders})
            ORDER BY id ASC
            """,
            proposal_ids,
        ).fetchall()
    return conn.execute(
        """
        SELECT * FROM proposals
        WHERE status IN ('approved', 'edited')
        ORDER BY id ASC
        """
    ).fetchall()


def build_execution_preflight(
    conn: sqlite3.Connection,
    *,
    roots: Optional[list[tuple[str, Path]]] = None,
) -> ExecutionPreflightResponse:
    """Compute calm pre-flight statistics for approved & edited proposals without mutating disk."""
    root_lookup = _root_map(roots)
    jf_root = root_lookup.get("jellyfin")
    c4_root = root_lookup.get("control4")
    jf_writable = is_mount_writable(jf_root) if jf_root else False
    c4_writable = is_mount_writable(c4_root) if c4_root else False
    any_writable = any(is_mount_writable(p) for p in root_lookup.values())

    proposal_rows = _select_ready_proposals(conn)
    if not proposal_rows:
        return ExecutionPreflightResponse(
            control4_mount_writable=c4_writable,
            jellyfin_mount_writable=jf_writable,
            any_mount_writable=any_writable,
        )

    c4_tracks = _load_latest_control4_tracks(conn)
    seen_paths: set[str] = set()
    summaries: list[PreflightProposalSummary] = []
    total_tracks = 0
    tag_writes = 0
    file_moves = 0
    oversized_art = 0
    c4_candidates = 0

    for p_row in proposal_rows:
        pid = int(p_row["id"])
        item_rows = conn.execute(
            "SELECT * FROM proposal_items WHERE proposal_id = ? ORDER BY id ASC",
            (pid,),
        ).fetchall()
        p_move_count = 0
        p_track_count = 0
        for ir in item_rows:
            cur_path_str = str(ir["current_path"])
            if cur_path_str in seen_paths:
                continue
            seen_paths.add(cur_path_str)
            p_track_count += 1
            total_tracks += 1

            changed = json.loads(ir["changed_fields_json"] or "[]")
            if any(f != "path" for f in changed):
                tag_writes += 1
            if str(ir["current_path"]) != str(ir["proposed_path"]):
                file_moves += 1
                p_move_count += 1

            cur_path = Path(cur_path_str)
            if cur_path.is_file():
                art_info = inspect_embedded_artwork(cur_path)
                if art_info.needs_optimization:
                    oversized_art += 1

            if str(ir["library_root"]) != "control4" and c4_tracks:
                match = find_matching_control4_track(
                    c4_tracks,
                    artist=ir["proposed_artist"] or ir["current_artist"],
                    album_artist=ir["proposed_album_artist"] or ir["current_album_artist"],
                    album=ir["proposed_album"] or ir["current_album"],
                    title=ir["proposed_title"] or ir["current_title"],
                    track_no=ir["proposed_track_no"] or ir["current_track_no"],
                    disc_no=ir["proposed_disc_no"] or ir["current_disc_no"],
                )
                if match is not None:
                    c4_candidates += 1

        summaries.append(
            PreflightProposalSummary(
                id=pid,
                kind=p_row["kind"],
                status=p_row["status"],
                summary=str(p_row["summary"]),
                track_count=p_track_count,
                move_count=p_move_count,
                target_album_artist=p_row["target_album_artist"],
                target_album=p_row["target_album"],
                target_year=p_row["target_year"],
            )
        )

    return ExecutionPreflightResponse(
        ready_proposals_count=len(summaries),
        total_tracks=total_tracks,
        tag_writes_count=tag_writes,
        file_moves_count=file_moves,
        oversized_artwork_count=oversized_art,
        control4_mirror_candidates=c4_candidates,
        control4_mount_writable=c4_writable,
        jellyfin_mount_writable=jf_writable,
        any_mount_writable=any_writable,
        proposals=summaries,
    )


import time as _time
import threading as _threading

_ATOMIC_LIVE_LOCK = _threading.Lock()
_ATOMIC_LIVE: dict[str, Any] = {
    "status": "idle",
    "batch_id": None,
    "phase": "idle",
    "processed": 0,
    "total": 0,
    "succeeded": 0,
    "failed": 0,
    "art_optimized": 0,
    "progress_pct": 0.0,
    "tracks_per_sec": 0.0,
    "eta_seconds": None,
    "current_file": "",
    "started_monotonic": None,
    "error": None,
}


def _update_atomic_live(**kwargs: Any) -> None:
    with _ATOMIC_LIVE_LOCK:
        _ATOMIC_LIVE.update(kwargs)
        total = int(_ATOMIC_LIVE.get("total") or 0)
        proc = int(_ATOMIC_LIVE.get("processed") or 0)
        if total > 0 and _ATOMIC_LIVE.get("status") == "running":
            _ATOMIC_LIVE["progress_pct"] = round(min(99.5, (proc / total) * 100.0), 1)
            t0 = _ATOMIC_LIVE.get("started_monotonic")
            if t0 and proc > 0:
                elapsed = max(0.1, _time.monotonic() - float(t0))
                rate = proc / elapsed
                _ATOMIC_LIVE["tracks_per_sec"] = round(rate, 2)
                rem = max(0, total - proc)
                _ATOMIC_LIVE["eta_seconds"] = int(rem / rate) if rate > 0 else None


def get_atomic_batch_live() -> dict[str, Any]:
    with _ATOMIC_LIVE_LOCK:
        out = dict(_ATOMIC_LIVE)
        out.pop("started_monotonic", None)
        return out


def finish_atomic_batch_live(
    status: str,
    *,
    batch_id: Optional[int] = None,
    total: Optional[int] = None,
    succeeded: Optional[int] = None,
    failed: Optional[int] = None,
    art_optimized: Optional[int] = None,
    error: Optional[str] = None,
) -> None:
    with _ATOMIC_LIVE_LOCK:
        if batch_id is not None:
            _ATOMIC_LIVE["batch_id"] = batch_id
        if total is not None:
            _ATOMIC_LIVE["total"] = total
            _ATOMIC_LIVE["processed"] = total
        if succeeded is not None:
            _ATOMIC_LIVE["succeeded"] = succeeded
        if failed is not None:
            _ATOMIC_LIVE["failed"] = failed
        if art_optimized is not None:
            _ATOMIC_LIVE["art_optimized"] = art_optimized
        _ATOMIC_LIVE["status"] = status
        _ATOMIC_LIVE["phase"] = "completed" if status != "failed" else "failed"
        _ATOMIC_LIVE["progress_pct"] = 100.0 if status != "failed" else _ATOMIC_LIVE.get("progress_pct", 0.0)
        _ATOMIC_LIVE["eta_seconds"] = 0
        _ATOMIC_LIVE["current_file"] = ""
        _ATOMIC_LIVE["error"] = error

def execute_approved_batch(
    conn: sqlite3.Connection,
    *,
    proposal_ids: Optional[list[int]] = None,
    optimize_artwork: bool = True,
    mirror_control4: bool = False,
    relocate_files: bool = False,
    roots: Optional[list[tuple[str, Path]]] = None,
    backup_art_dir: Optional[Path] = None,
) -> ExecutionBatchRecord:
    """
    Execute all approved/edited proposals with strict snapshot-before-write guarantees:
      1. Snapshot every audio file's complete tag dictionary & path into rollback_items BEFORE modifying it.
      2. Write mutagen tags in-place first (per-file error isolation; never abort batch silently).
      3. Optionally optimize embedded cover art (<= 800x800, <= 500 KB JPEG) after saving original bytes to /data/rollback_art.
      4. Optionally move atomically to canonical layout Album Artist/Album (Year)/Disc-Track - Title.ext,
         relocating album art sidecars before pruning newly emptied source directories.
      5. Optionally mirror canonical tag + cover art updates to matching tracks in Control4
         (keeping Control4 paths intact and recording each mirrored track in rollback_items).
    """
    configured_roots = roots if roots is not None else parse_configured_roots()
    root_lookup = _root_map(configured_roots)
    allowed_roots = get_allowed_root_paths(configured_roots)

    proposal_rows = _select_ready_proposals(conn, proposal_ids)
    if not proposal_rows:
        raise ValueError("No approved or edited proposals are queued for execution")

    # Collect deduplicated work items (if two approved proposals touch the same file, merge fields)
    work_by_path: dict[str, dict[str, Any]] = {}
    selected_proposal_ids: list[int] = []
    for p_row in proposal_rows:
        pid = int(p_row["id"])
        selected_proposal_ids.append(pid)
        item_rows = conn.execute(
            "SELECT * FROM proposal_items WHERE proposal_id = ? ORDER BY id ASC",
            (pid,),
        ).fetchall()
        for ir in item_rows:
            cur_path = str(ir["current_path"])
            if cur_path not in work_by_path:
                work_by_path[cur_path] = {
                    "proposal_id": pid,
                    "proposal_item_id": int(ir["id"]),
                    "library_root": str(ir["library_root"]),
                    "current_path": cur_path,
                    "proposed_path": str(ir["proposed_path"]),
                    "artist": ir["proposed_artist"],
                    "album_artist": ir["proposed_album_artist"],
                    "album": ir["proposed_album"],
                    "title": ir["proposed_title"],
                    "year": ir["proposed_year"],
                    "disc_no": ir["proposed_disc_no"],
                    "track_no": ir["proposed_track_no"],
                }
            else:
                # Prefer later explicit consolidation/normalization values if non-null
                existing = work_by_path[cur_path]
                for field_name, col_name in (
                    ("artist", "proposed_artist"),
                    ("album_artist", "proposed_album_artist"),
                    ("album", "proposed_album"),
                    ("title", "proposed_title"),
                    ("year", "proposed_year"),
                    ("disc_no", "proposed_disc_no"),
                    ("track_no", "proposed_track_no"),
                ):
                    if ir[col_name] is not None:
                        existing[field_name] = ir[col_name]
                existing["proposed_path"] = str(ir["proposed_path"])

    work_items = list(work_by_path.values())
    if not work_items:
        raise ValueError("Selected proposals contain zero track items")

    # Verify target mounts are writable before starting batch
    touched_roots = {w["library_root"] for w in work_items}
    for root_label in touched_roots:
        r_path = root_lookup.get(root_label)
        if r_path is None or not is_mount_writable(r_path):
            raise PermissionError(
                f"Mount '{root_label}' ({r_path.as_posix() if r_path else 'unconfigured'}) is read-only. "
                "Run scripts/enable-rw-pass3.ps1 after verifying the E2E rollback test."
            )

    c4_root = root_lookup.get("control4")
    c4_mirror_enabled = bool(mirror_control4 and c4_root and is_mount_writable(c4_root))
    c4_tracks = _load_latest_control4_tracks(conn) if c4_mirror_enabled else []
    art_dir = get_rollback_art_dir(backup_art_dir)

    now = _utc_now()
    cur = conn.execute(
        """
        INSERT INTO execution_batches (
            status, started_at, optimize_artwork, mirror_control4, relocate_files,
            total_items, proposal_ids_json
        ) VALUES ('running', ?, ?, ?, ?, ?, ?)
        """,
        (
            now,
            1 if optimize_artwork else 0,
            1 if c4_mirror_enabled else 0,
            1 if relocate_files else 0,
            len(work_items),
            json.dumps(selected_proposal_ids),
        ),
    )
    batch_id = int(cur.lastrowid)
    conn.commit()
    _update_atomic_live(
        status="running",
        batch_id=batch_id,
        phase="writing_tags",
        processed=0,
        total=len(work_items),
        succeeded=0,
        failed=0,
        art_optimized=0,
        progress_pct=0.0,
        tracks_per_sec=0.0,
        eta_seconds=None,
        current_file="Starting batch...",
        started_monotonic=_time.monotonic(),
        error=None,
    )

    succeeded = 0
    failed = 0
    art_opt_count = 0
    art_bytes_saved = 0
    mirrored_count = 0
    mirrored_c4_paths: set[str] = set()
    pending_dir_cleanup: list[tuple[Path, Path, int]] = []  # (src_dir, dst_dir, rollback_item_id)

    for _idx, work in enumerate(work_items, 1):
        _rel_disp = "/".join(Path(work["current_path"]).parts[-3:])
        _update_atomic_live(
            phase="writing_tags",
            processed=_idx - 1,
            succeeded=succeeded,
            failed=failed,
            art_optimized=art_opt_count,
            current_file=_rel_disp,
        )
        executed_at = _utc_now()
        lib_root_label = work["library_root"]
        root_path = root_lookup[lib_root_label]
        orig_path = Path(work["current_path"])

        applied_tags = {
            "artist": work["artist"],
            "album_artist": work["album_artist"],
            "album": work["album"],
            "title": work["title"],
            "year": work["year"],
            "disc_no": work["disc_no"],
            "track_no": work["track_no"],
        }

        snapshot_dict: dict[str, Any] = {}
        final_path_str = orig_path.as_posix()
        art_backup_path: Optional[str] = None
        art_orig_mime: Optional[str] = None
        art_orig_bytes = 0
        art_new_bytes = 0
        rollback_item_id: Optional[int] = None

        try:
            resolved_src = ensure_within_roots(orig_path, allowed_roots)
            if not resolved_src.is_file():
                raise FileNotFoundError(f"Audio file not found on disk: {resolved_src}")

            # 1. MANDATORY SNAPSHOT BEFORE WRITE
            snapshot_dict = snapshot_audio_file(resolved_src, library_root=lib_root_label)
            item_cur = conn.execute(
                """
                INSERT INTO rollback_items (
                    batch_id, proposal_id, proposal_item_id, library_root, is_control4_mirror,
                    original_path, new_path, original_tags_json, applied_tags_json,
                    status, executed_at
                ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, 'completed', ?)
                """,
                (
                    batch_id,
                    work["proposal_id"],
                    work["proposal_item_id"],
                    lib_root_label,
                    resolved_src.as_posix(),
                    resolved_src.as_posix(),
                    json.dumps(snapshot_dict),
                    json.dumps(applied_tags),
                    executed_at,
                ),
            )
            rollback_item_id = int(item_cur.lastrowid)
            conn.commit()

            # 2. WRITE TAGS FIRST (in-place)
            write_audio_tags(resolved_src, applied_tags)

            # 3. OPTIONAL CONTROL4 COVER ART OPTIMIZATION (with /data/rollback_art snapshot)
            if optimize_artwork:
                art_res = optimize_embedded_artwork(resolved_src, backup_dir=art_dir)
                if art_res.optimized:
                    art_backup_path = art_res.backup_path
                    art_orig_mime = art_res.original_mime
                    art_orig_bytes = art_res.original_bytes
                    art_new_bytes = art_res.new_bytes
                    art_opt_count += 1
                    art_bytes_saved += max(0, art_res.original_bytes - art_res.new_bytes)

            # 4. OPTIONAL ATOMIC FILE RELOCATION
            if relocate_files:
                target_path = compute_safe_canonical_path(
                    root_path,
                    album_artist=applied_tags["album_artist"] or snapshot_dict.get("album_artist") or "Unknown Artist",
                    album=applied_tags["album"] or snapshot_dict.get("album") or resolved_src.parent.name or "Untitled Album",
                    year=applied_tags["year"],
                    disc_no=applied_tags["disc_no"],
                    track_no=applied_tags["track_no"],
                    title=applied_tags["title"] or snapshot_dict.get("title") or resolved_src.stem,
                    original_path=resolved_src,
                )
                moved_path = move_file_atomic(resolved_src, target_path, allowed_roots)
                final_path_str = moved_path.as_posix()
                if moved_path.parent.resolve() != resolved_src.parent.resolve():
                    pending_dir_cleanup.append((resolved_src.parent.resolve(), moved_path.parent.resolve(), rollback_item_id))

            conn.execute(
                """
                UPDATE rollback_items
                SET new_path = ?, artwork_backup_path = ?, artwork_original_mime = ?,
                    artwork_original_bytes = ?, artwork_new_bytes = ?, status = 'completed'
                WHERE id = ?
                """,
                (
                    final_path_str,
                    art_backup_path,
                    art_orig_mime,
                    art_orig_bytes,
                    art_new_bytes,
                    rollback_item_id,
                ),
            )

            # Update tracks table index to reflect updated path & tags immediately
            conn.execute(
                """
                UPDATE tracks
                SET path = ?, folder_path = ?, artist = ?, album_artist = ?,
                    album = ?, title = ?, track_no = ?, disc_no = ?, year = ?
                WHERE path = ?
                """,
                (
                    final_path_str,
                    Path(final_path_str).parent.as_posix(),
                    applied_tags["artist"],
                    applied_tags["album_artist"],
                    applied_tags["album"],
                    applied_tags["title"],
                    applied_tags["track_no"],
                    applied_tags["disc_no"],
                    applied_tags["year"],
                    resolved_src.as_posix(),
                ),
            )
            conn.commit()
            succeeded += 1

            # 5. OPTIONAL CONTROL4 MIRROR (Tags & Artwork only — keeps Control4 folder layout intact!)
            if c4_mirror_enabled and lib_root_label != "control4" and c4_tracks:
                matched_c4 = find_matching_control4_track(
                    c4_tracks,
                    artist=applied_tags["artist"] or snapshot_dict.get("artist"),
                    album_artist=applied_tags["album_artist"] or snapshot_dict.get("album_artist"),
                    album=applied_tags["album"] or snapshot_dict.get("album"),
                    title=applied_tags["title"] or snapshot_dict.get("title"),
                    track_no=applied_tags["track_no"] or snapshot_dict.get("track_no"),
                    disc_no=applied_tags["disc_no"] or snapshot_dict.get("disc_no"),
                )
                if matched_c4 and str(matched_c4["path"]) not in mirrored_c4_paths:
                    c4_path_str = str(matched_c4["path"])
                    mirrored_c4_paths.add(c4_path_str)
                    c4_exec_at = _utc_now()
                    c4_rb_id: Optional[int] = None
                    try:
                        c4_file = ensure_within_roots(Path(c4_path_str), allowed_roots)
                        if not c4_file.is_file():
                            raise FileNotFoundError(f"Control4 track not found: {c4_file}")
                        c4_snapshot = snapshot_audio_file(c4_file, library_root="control4")
                        c4_cur = conn.execute(
                            """
                            INSERT INTO rollback_items (
                                batch_id, proposal_id, proposal_item_id, library_root, is_control4_mirror,
                                original_path, new_path, original_tags_json, applied_tags_json,
                                status, executed_at
                            ) VALUES (?, ?, ?, 'control4', 1, ?, ?, ?, ?, 'completed', ?)
                            """,
                            (
                                batch_id,
                                work["proposal_id"],
                                work["proposal_item_id"],
                                c4_file.as_posix(),
                                c4_file.as_posix(),
                                json.dumps(c4_snapshot),
                                json.dumps(applied_tags),
                                c4_exec_at,
                            ),
                        )
                        c4_rb_id = int(c4_cur.lastrowid)
                        conn.commit()

                        write_audio_tags(c4_file, applied_tags)
                        c4_art_backup: Optional[str] = None
                        c4_art_mime: Optional[str] = None
                        c4_art_orig = 0
                        c4_art_new = 0
                        if optimize_artwork:
                            c4_art_res = optimize_embedded_artwork(c4_file, backup_dir=art_dir)
                            if c4_art_res.optimized:
                                c4_art_backup = c4_art_res.backup_path
                                c4_art_mime = c4_art_res.original_mime
                                c4_art_orig = c4_art_res.original_bytes
                                c4_art_new = c4_art_res.new_bytes
                                art_opt_count += 1
                                art_bytes_saved += max(0, c4_art_orig - c4_art_new)

                        conn.execute(
                            """
                            UPDATE rollback_items
                            SET artwork_backup_path = ?, artwork_original_mime = ?,
                                artwork_original_bytes = ?, artwork_new_bytes = ?, status = 'completed'
                            WHERE id = ?
                            """,
                            (c4_art_backup, c4_art_mime, c4_art_orig, c4_art_new, c4_rb_id),
                        )
                        conn.execute(
                            """
                            UPDATE tracks
                            SET artist = ?, album_artist = ?, album = ?, title = ?,
                                track_no = ?, disc_no = ?, year = ?
                            WHERE path = ?
                            """,
                            (
                                applied_tags["artist"],
                                applied_tags["album_artist"],
                                applied_tags["album"],
                                applied_tags["title"],
                                applied_tags["track_no"],
                                applied_tags["disc_no"],
                                applied_tags["year"],
                                c4_file.as_posix(),
                            ),
                        )
                        conn.commit()
                        mirrored_count += 1
                        succeeded += 1
                    except Exception as c4_exc:
                        failed += 1
                        if c4_rb_id is not None:
                            conn.execute(
                                "UPDATE rollback_items SET status = 'failed', error_message = ? WHERE id = ?",
                                (str(c4_exc), c4_rb_id),
                            )
                        else:
                            conn.execute(
                                """
                                INSERT INTO rollback_items (
                                    batch_id, proposal_id, proposal_item_id, library_root, is_control4_mirror,
                                    original_path, new_path, original_tags_json, applied_tags_json,
                                    status, error_message, executed_at
                                ) VALUES (?, ?, ?, 'control4', 1, ?, ?, '{}', ?, 'failed', ?, ?)
                                """,
                                (
                                    batch_id,
                                    work["proposal_id"],
                                    work["proposal_item_id"],
                                    c4_path_str,
                                    c4_path_str,
                                    json.dumps(applied_tags),
                                    str(c4_exc),
                                    c4_exec_at,
                                ),
                            )
                        conn.commit()

        except Exception as exc:
            failed += 1
            if rollback_item_id is not None:
                conn.execute(
                    "UPDATE rollback_items SET status = 'failed', error_message = ? WHERE id = ?",
                    (str(exc), rollback_item_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO rollback_items (
                        batch_id, proposal_id, proposal_item_id, library_root, is_control4_mirror,
                        original_path, new_path, original_tags_json, applied_tags_json,
                        status, error_message, executed_at
                    ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, 'failed', ?, ?)
                    """,
                    (
                        batch_id,
                        work["proposal_id"],
                        work["proposal_item_id"],
                        lib_root_label,
                        orig_path.as_posix(),
                        orig_path.as_posix(),
                        json.dumps(snapshot_dict),
                        json.dumps(applied_tags),
                        str(exc),
                        executed_at,
                    ),
                )
            conn.commit()

    _update_atomic_live(
        phase="finalizing",
        processed=len(work_items),
        succeeded=succeeded,
        failed=failed,
        art_optimized=art_opt_count,
        current_file="Relocating sidecars & finalizing batch...",
    )
    # 6. RELOCATE ALBUM ART SIDECARS & PRUNE EMPTIED SOURCE DIRECTORIES
    processed_src_dirs: set[Path] = set()
    for src_dir, dst_dir, rb_id in pending_dir_cleanup:
        if src_dir in processed_src_dirs:
            continue
        processed_src_dirs.add(src_dir)
        try:
            moved_sidecars = relocate_album_sidecars(src_dir, dst_dir, allowed_roots)
            if moved_sidecars:
                conn.execute(
                    "UPDATE rollback_items SET sidecar_moves_json = ? WHERE id = ?",
                    (json.dumps(moved_sidecars), rb_id),
                )
            # Determine matching root to stop directory pruning cleanly
            stop_root = next(
                (r for r in allowed_roots if src_dir == r or r in src_dir.parents),
                None,
            )
            if stop_root is not None:
                prune_empty_directories(src_dir, stop_root)
        except Exception:
            # Sidecar cleanup must never corrupt completed audio items
            pass

    total_executed = succeeded + failed
    if failed == 0 and succeeded > 0:
        final_status = "completed"
    elif succeeded > 0 and failed > 0:
        final_status = "completed_with_errors"
    else:
        final_status = "failed"

    completed_at = _utc_now()
    conn.execute(
        """
        UPDATE execution_batches
        SET status = ?, completed_at = ?, total_items = ?, succeeded_items = ?,
            failed_items = ?, artwork_optimized_count = ?, artwork_bytes_saved = ?,
            mirrored_items_count = ?
        WHERE id = ?
        """,
        (
            final_status,
            completed_at,
            total_executed,
            succeeded,
            failed,
            art_opt_count,
            art_bytes_saved,
            mirrored_count,
            batch_id,
        ),
    )

    # Mark consumed proposals as 'applied' when at least one item succeeded
    if succeeded > 0 and selected_proposal_ids:
        for id_chunk in chunk_ids(selected_proposal_ids):
            placeholders = ",".join("?" for _ in id_chunk)
            conn.execute(
                f"UPDATE proposals SET status = 'applied', updated_at = ? WHERE id IN ({placeholders})",
                [completed_at, *id_chunk],
            )
    if succeeded > 0:
        increment_control4_dirty(delta=succeeded, conn=conn)

    conn.commit()
    batch = get_execution_batch(conn, batch_id)
    assert batch is not None
    return batch


def list_execution_batches(conn: sqlite3.Connection) -> ExecutionBatchListResponse:
    rows = conn.execute(
        "SELECT * FROM execution_batches ORDER BY id DESC"
    ).fetchall()
    batches = [_row_to_batch(r) for r in rows]
    return ExecutionBatchListResponse(items=batches, total=len(batches))


def get_execution_batch(
    conn: sqlite3.Connection,
    batch_id: int,
) -> Optional[ExecutionBatchRecord]:
    row = conn.execute(
        "SELECT * FROM execution_batches WHERE id = ?",
        (batch_id,),
    ).fetchone()
    if not row:
        return None
    item_rows = conn.execute(
        "SELECT * FROM rollback_items WHERE batch_id = ? ORDER BY id ASC",
        (batch_id,),
    ).fetchall()
    return _row_to_batch(row, [_row_to_rollback_item(ir) for ir in item_rows])


def rollback_execution_batch(
    conn: sqlite3.Connection,
    batch_id: int,
    *,
    roots: Optional[list[tuple[str, Path]]] = None,
    backup_art_dir: Optional[Path] = None,
) -> Optional[RollbackBatchResponse]:
    """
    One-click Batch Rollback:
      1. Move every audio file back to its exact original path.
      2. Move relocated album art sidecars back to their original directory.
      3. Restore exact original embedded tags (removing tags that were previously absent).
      4. Restore exact original embedded artwork bytes from /data/rollback_art when optimized.
      5. Prune emptied canonical directories and reopen affected proposals back to 'approved'.
    """
    batch_row = conn.execute(
        "SELECT * FROM execution_batches WHERE id = ?",
        (batch_id,),
    ).fetchone()
    if not batch_row:
        return None
    if batch_row["status"] == "rolled_back":
        raise ValueError(f"Batch #{batch_id} has already been rolled back")

    configured_roots = roots if roots is not None else parse_configured_roots()
    allowed_roots = get_allowed_root_paths(configured_roots)
    art_dir = get_rollback_art_dir(backup_art_dir)

    item_rows = conn.execute(
        "SELECT * FROM rollback_items WHERE batch_id = ? ORDER BY id DESC",
        (batch_id,),
    ).fetchall()

    restored = 0
    failed_restores = 0
    restored_art = 0
    restored_sidecars = 0
    dirs_to_prune: list[Path] = []
    now = _utc_now()

    for ir in item_rows:
        item_id = int(ir["id"])
        if ir["status"] != "completed":
            continue

        orig_path = Path(str(ir["original_path"]))
        new_path = Path(str(ir["new_path"]))
        orig_tags = json.loads(ir["original_tags_json"] or "{}")
        sidecar_moves = json.loads(ir["sidecar_moves_json"] or "[]")
        art_backup_path = ir["artwork_backup_path"]
        art_orig_mime = ir["artwork_original_mime"]

        try:
            current_location = ensure_within_roots(new_path, allowed_roots)
            target_orig = ensure_within_roots(orig_path, allowed_roots)

            # 1. Restore audio file back to exact original path
            if current_location != target_orig:
                moved_back = move_file_atomic(
                    current_location,
                    target_orig,
                    allowed_roots,
                    allow_overwrite_exact=True,
                )
                dirs_to_prune.append(current_location.parent.resolve())
            else:
                moved_back = current_location

            # 2. Restore relocated album art sidecars back to their original folder
            for sm in sidecar_moves:
                src_sc = Path(sm["to"])
                dst_sc = Path(sm["from"])
                if src_sc.is_file():
                    move_file_atomic(src_sc, dst_sc, allowed_roots, allow_overwrite_exact=True)
                    restored_sidecars += 1

            # 3. Restore exact original embedded tags (including stripped MusicBrainz IDs)
            restore_res = restore_audio_tags_snapshot(moved_back, orig_tags)
            if not restore_res.ok:
                raise RuntimeError(restore_res.error or f"Failed restoring tags on {moved_back}")

            # 4. Restore exact original embedded artwork bytes from /data/rollback_art
            if art_backup_path:
                restore_embedded_artwork(
                    moved_back,
                    art_backup_path,
                    original_mime=art_orig_mime,
                    backup_dir=art_dir,
                )
                restored_art += 1

            # Update rollback item + tracks index
            conn.execute(
                """
                UPDATE rollback_items
                SET status = 'rolled_back', rolled_back_at = ?, error_message = NULL
                WHERE id = ?
                """,
                (now, item_id),
            )
            refreshed = extract_tags_readonly(moved_back, library_root=str(ir["library_root"]))
            conn.execute(
                """
                UPDATE tracks
                SET path = ?, folder_path = ?, artist = ?, album_artist = ?,
                    album = ?, title = ?, track_no = ?, disc_no = ?, year = ?,
                    mtime = ?, file_size = ?
                WHERE path = ?
                """,
                (
                    refreshed["path"],
                    refreshed["folder_path"],
                    refreshed["artist"],
                    refreshed["album_artist"],
                    refreshed["album"],
                    refreshed["title"],
                    refreshed["track_no"],
                    refreshed["disc_no"],
                    refreshed["year"],
                    refreshed["mtime"],
                    refreshed["file_size"],
                    new_path.as_posix(),
                ),
            )
            restored += 1
        except Exception as exc:
            failed_restores += 1
            conn.execute(
                """
                UPDATE rollback_items
                SET status = 'rollback_failed', error_message = ?
                WHERE id = ?
                """,
                (str(exc), item_id),
            )

    # Prune canonical directories left empty after files moved back
    for d in dirs_to_prune:
        stop_root = next((r for r in allowed_roots if d == r or r in d.parents), None)
        if stop_root is not None:
            prune_empty_directories(d, stop_root)

    # Reopen applied proposals so user can re-edit or re-execute cleanly
    proposal_ids = [int(x) for x in json.loads(batch_row["proposal_ids_json"] or "[]")]
    reopened = 0
    if failed_restores == 0 and proposal_ids:
        for id_chunk in chunk_ids(proposal_ids):
            placeholders = ",".join("?" for _ in id_chunk)
            cur = conn.execute(
                f"UPDATE proposals SET status = 'approved', updated_at = ? WHERE status = 'applied' AND id IN ({placeholders})",
                [now, *id_chunk],
            )
            reopened += int(cur.rowcount or 0)

    if restored > 0:
        increment_control4_dirty(delta=restored, conn=conn)

    next_batch_status = "rolled_back" if failed_restores == 0 else "completed_with_errors"
    conn.execute(
        """
        UPDATE execution_batches
        SET status = ?, rolled_back_at = ?, error_message = ?
        WHERE id = ?
        """,
        (
            next_batch_status,
            now if failed_restores == 0 else None,
            f"{failed_restores} item(s) failed to restore" if failed_restores > 0 else None,
            batch_id,
        ),
    )
    conn.commit()

    updated_batch = get_execution_batch(conn, batch_id)
    assert updated_batch is not None
    return RollbackBatchResponse(
        batch=updated_batch,
        restored_items=restored,
        failed_restorations=failed_restores,
        restored_artwork_count=restored_art,
        restored_sidecars_count=restored_sidecars,
        reopened_proposals_count=reopened,
    )


# ===========================================================================
# MM Pass 3 — Atomic Music Rollback Journal & Live Apply Job Engine
# ===========================================================================


def _resolve_music_allowed_roots(
    *,
    music_root: Optional[Path] = None,
    roots: Optional[list[tuple[str, Path]]] = None,
) -> list[Path]:
    allowed: list[Path] = []
    seen: set[str] = set()

    def _add(p: Optional[Path]) -> None:
        if p is None:
            return
        resolved = p.resolve()
        key = resolved.as_posix().lower()
        if key not in seen:
            seen.add(key)
            allowed.append(resolved)

    if music_root is not None:
        _add(music_root)
    else:
        _add(get_settings().music_root)

    if roots is not None:
        for _lbl, p in roots:
            _add(p)
    else:
        for _lbl, p in parse_configured_roots():
            _add(p)

    return allowed


def _row_to_music_rollback_item(row: sqlite3.Row) -> dict[str, Any]:
    keys = set(row.keys())
    return {
        "id": int(row["id"]),
        "batch_id": int(row["batch_id"]),
        "track_id": row["track_id"],
        "finding_id": row["finding_id"] if "finding_id" in keys else None,
        "proposal_id": row["proposal_id"] if "proposal_id" in keys else None,
        "original_path": str(row["original_path"]),
        "new_path": str(row["new_path"]),
        "original_tags": json.loads(row["original_tags_json"] or "{}"),
        "applied_tags": json.loads(row["applied_tags_json"] or "{}"),
        "stripped_mb_ids": json.loads(row["stripped_mb_ids_json"] or "{}") if "stripped_mb_ids_json" in keys else {},
        "writer_status": str(row["writer_status"]) if "writer_status" in keys and row["writer_status"] else "ok",
        "file_moved": bool(row["file_moved"]) if "file_moved" in keys else (str(row["original_path"]) != str(row["new_path"])),
        "status": str(row["status"]),
        "error_message": row["error_message"],
        "executed_at": str(row["executed_at"]),
        "rolled_back_at": row["rolled_back_at"],
    }


def _row_to_music_rollback_batch(
    row: sqlite3.Row,
    items: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    keys = set(row.keys())
    total = int(row["total_items"] or 0)
    processed = int(row["processed_items"] or 0) if "processed_items" in keys else (
        int(row["succeeded_items"] or 0) + int(row["failed_items"] or 0)
    )
    skipped = int(row["skipped_items"] or 0) if "skipped_items" in keys else 0
    progress_pct = round((processed / total) * 100.0, 1) if total > 0 else (
        100.0 if row["status"] in {"completed", "completed_with_errors", "failed", "rolled_back"} else 0.0
    )
    return {
        "batch_id": int(row["id"]),
        "job_id": row["job_id"] if "job_id" in keys else None,
        "created_at": (row["created_at"] if "created_at" in keys and row["created_at"] else str(row["started_at"])),
        "started_at": str(row["started_at"]),
        "completed_at": row["completed_at"],
        "rolled_back_at": row["rolled_back_at"],
        "description": (row["description"] if "description" in keys and row["description"] else (row["notes"] or "")),
        "status": str(row["status"]),
        "relocate_files": bool(row["relocate_files"]),
        "total_items": total,
        "processed_items": processed,
        "succeeded_items": int(row["succeeded_items"] or 0),
        "skipped_items": skipped,
        "failed_items": int(row["failed_items"] or 0),
        "progress_pct": progress_pct,
        "trigger_jellyfin_refresh": bool(row["trigger_jellyfin_refresh"]) if "trigger_jellyfin_refresh" in keys else True,
        "jellyfin_refresh_status": row["jellyfin_refresh_status"] if "jellyfin_refresh_status" in keys else None,
        "finding_ids": json.loads(row["finding_ids_json"] or "[]") if "finding_ids_json" in keys else [],
        "proposal_ids": json.loads(row["proposal_ids_json"] or "[]") if "proposal_ids_json" in keys else [],
        "error_message": row["error_message"],
        "items": items if items is not None else [],
    }


def _unwrap_tag_value(val: Any) -> Any:
    import ast
    cur = val
    for _ in range(20):
        if isinstance(cur, dict):
            if "to" in cur:
                cur = cur["to"]
                continue
            if "value" in cur:
                cur = cur["value"]
                continue
            if "target" in cur:
                cur = cur["target"]
                continue
            return None
        if isinstance(cur, str):
            s = cur.strip()
            if s.startswith("{") and s.endswith("}") and ("'from'" in s or '"from"' in s) and ("'to'" in s or '"to"' in s):
                parsed = None
                try:
                    parsed = json.loads(s)
                except Exception:
                    try:
                        parsed = ast.literal_eval(s)
                    except Exception:
                        parsed = None
                if isinstance(parsed, dict) and ("to" in parsed or "value" in parsed or "target" in parsed):
                    cur = parsed
                    continue
        break
    if isinstance(cur, (dict, list)):
        return None
    return cur


def _extract_tags_from_diff(diff: dict[str, Any]) -> dict[str, Any]:
    tags: dict[str, Any] = {}
    key_map = (
        ("artist", ("artist", "proposed_artist")),
        ("album_artist", ("album_artist", "proposed_album_artist", "target_album_artist")),
        ("album", ("album", "proposed_album", "target_album")),
        ("title", ("title", "proposed_title")),
        ("track_no", ("track_no", "proposed_track_no")),
        ("disc_no", ("disc_no", "proposed_disc_no")),
        ("disc_total", ("disc_total", "proposed_disc_total")),
        ("year", ("year", "proposed_year", "target_year")),
    )
    for canonical, candidates in key_map:
        for cand in candidates:
            if cand in diff and diff[cand] is not None:
                clean = _unwrap_tag_value(diff[cand])
                if clean is not None:
                    tags[canonical] = clean
                    break
    return tags


def _resolve_music_apply_work_items(
    conn: sqlite3.Connection,
    *,
    items: Optional[list[dict[str, Any]]] = None,
    finding_ids: Optional[list[int]] = None,
    proposal_ids: Optional[list[int]] = None,
) -> tuple[list[dict[str, Any]], list[int], list[int]]:
    """
    Merge explicit track mutations, Pass 2 audit findings (`music_audit_findings`),
    and approved Pass 2 proposals (`proposals` + `proposal_items`) into deduplicated
    per-file work items.
    """
    work_by_path: dict[str, dict[str, Any]] = {}
    resolved_finding_ids: list[int] = []
    resolved_proposal_ids: list[int] = []

    def _merge_work(
        *,
        path_str: str,
        tags: dict[str, Any],
        track_id: Optional[int] = None,
        finding_id: Optional[int] = None,
        proposal_id: Optional[int] = None,
        target_path: Optional[str] = None,
    ) -> None:
        cleaned_path = Path(path_str).as_posix()
        if cleaned_path not in work_by_path:
            work_by_path[cleaned_path] = {
                "path": cleaned_path,
                "track_id": track_id,
                "finding_id": finding_id,
                "proposal_id": proposal_id,
                "tags": dict(tags),
                "target_path": Path(target_path).as_posix() if target_path else None,
            }
        else:
            existing = work_by_path[cleaned_path]
            existing["tags"].update(tags)
            if track_id is not None and existing["track_id"] is None:
                existing["track_id"] = track_id
            if finding_id is not None and existing["finding_id"] is None:
                existing["finding_id"] = finding_id
            if proposal_id is not None and existing["proposal_id"] is None:
                existing["proposal_id"] = proposal_id
            if target_path:
                existing["target_path"] = Path(target_path).as_posix()

    # 1. Explicit track mutations
    for raw_item in items or []:
        path_val = raw_item.get("path")
        track_id_val = raw_item.get("track_id")
        if not path_val and track_id_val is not None:
            trow = conn.execute(
                "SELECT id, path FROM music_tracks WHERE id = ?",
                (int(track_id_val),),
            ).fetchone()
            if trow is None:
                trow = conn.execute(
                    "SELECT id, path FROM tracks WHERE id = ?",
                    (int(track_id_val),),
                ).fetchone()
            if trow is not None:
                path_val = str(trow["path"])
        if not path_val:
            raise ValueError("Each apply item must provide either 'path' or a valid 'track_id'")
        tags_dict = dict(raw_item.get("tags") or {})
        # Allow top-level shorthand keys if caller passed them outside `tags`
        for k in ("artist", "album_artist", "album", "title", "track_no", "disc_no", "disc_total", "year"):
            if k in raw_item and k not in tags_dict:
                tags_dict[k] = raw_item[k]
        _merge_work(
            path_str=str(path_val),
            tags=tags_dict,
            track_id=int(track_id_val) if track_id_val is not None else None,
            finding_id=raw_item.get("finding_id"),
            proposal_id=raw_item.get("proposal_id"),
            target_path=raw_item.get("target_path"),
        )

    # 2. Pass 2 Music Audit Findings (`music_audit_findings`)
    if finding_ids:
        unique_fids = sorted({int(fid) for fid in finding_ids})
        finding_rows: list[sqlite3.Row] = []
        for id_chunk in chunk_ids(unique_fids):
            placeholders = ",".join("?" for _ in id_chunk)
            finding_rows.extend(
                conn.execute(
                    f"SELECT * FROM music_audit_findings WHERE id IN ({placeholders}) ORDER BY id ASC",
                    id_chunk,
                ).fetchall()
            )
        for frow in finding_rows:
            fid = int(frow["id"])
            diff = json.loads(frow["proposed_diff_json"] or "{}") if "proposed_diff_json" in frow.keys() else {}
            tag_updates = _extract_tags_from_diff(diff)
            if not tag_updates:
                continue
            resolved_finding_ids.append(fid)

            # Resolve target tracks: specific track_id -> track_ids list -> folder/cluster tracks
            target_track_rows: list[sqlite3.Row] = []
            if frow["track_id"] is not None:
                tr = conn.execute(
                    "SELECT id, path FROM music_tracks WHERE id = ?",
                    (int(frow["track_id"]),),
                ).fetchone()
                if tr is not None:
                    target_track_rows.append(tr)
            elif isinstance(diff.get("track_ids"), list) and diff["track_ids"]:
                tids = [int(x) for x in diff["track_ids"]]
                for tchunk in chunk_ids(tids):
                    ph = ",".join("?" for _ in tchunk)
                    target_track_rows.extend(
                        conn.execute(
                            f"SELECT id, path FROM music_tracks WHERE id IN ({ph}) ORDER BY id ASC",
                            tchunk,
                        ).fetchall()
                    )
            elif frow["folder_id"] is not None:
                folder_row = conn.execute(
                    "SELECT id, rel_path, cluster_root_rel_path, role FROM music_folders WHERE id = ?",
                    (int(frow["folder_id"]),),
                ).fetchone()
                if folder_row is not None:
                    if folder_row["role"] == "BOX_SET_ROOT" or diff.get("scope") == "cluster":
                        cluster_rel = folder_row["cluster_root_rel_path"] or folder_row["rel_path"]
                        target_track_rows = conn.execute(
                            "SELECT id, path FROM music_tracks WHERE cluster_root_rel_path = ? ORDER BY id ASC",
                            (cluster_rel,),
                        ).fetchall()
                    else:
                        target_track_rows = conn.execute(
                            "SELECT id, path FROM music_tracks WHERE folder_id = ? ORDER BY id ASC",
                            (int(frow["folder_id"]),),
                        ).fetchall()

            for tr in target_track_rows:
                _merge_work(
                    path_str=str(tr["path"]),
                    tags=tag_updates,
                    track_id=int(tr["id"]),
                    finding_id=fid,
                )

    # 3. Approved / Edited Proposals (`proposals` + `proposal_items`)
    if proposal_ids is not None:
        if len(proposal_ids) > 0:
            unique_pids = sorted({int(pid) for pid in proposal_ids})
            p_rows: list[sqlite3.Row] = []
            for id_chunk in chunk_ids(unique_pids):
                placeholders = ",".join("?" for _ in id_chunk)
                p_rows.extend(
                    conn.execute(
                        f"""
                        SELECT * FROM proposals
                        WHERE status IN ('approved', 'edited') AND id IN ({placeholders})
                        ORDER BY id ASC
                        """,
                        id_chunk,
                    ).fetchall()
                )
        else:
            p_rows = []
    elif not items and not finding_ids:
        # Default fallback: pick all approved/edited proposals if caller sent empty payload
        p_rows = conn.execute(
            "SELECT * FROM proposals WHERE status IN ('approved', 'edited') ORDER BY id ASC"
        ).fetchall()
    else:
        p_rows = []

    for prow in p_rows:
        pid = int(prow["id"])
        resolved_proposal_ids.append(pid)
        pi_rows = conn.execute(
            "SELECT * FROM proposal_items WHERE proposal_id = ? ORDER BY id ASC",
            (pid,),
        ).fetchall()
        for ir in pi_rows:
            tags = {
                "artist": ir["proposed_artist"],
                "album_artist": ir["proposed_album_artist"],
                "album": ir["proposed_album"],
                "title": ir["proposed_title"],
                "year": ir["proposed_year"],
                "disc_no": ir["proposed_disc_no"],
                "track_no": ir["proposed_track_no"],
            }
            _merge_work(
                path_str=str(ir["current_path"]),
                tags=tags,
                track_id=ir["track_id"],
                proposal_id=pid,
                target_path=str(ir["proposed_path"]) if ir["proposed_path"] else None,
            )

    return list(work_by_path.values()), resolved_finding_ids, resolved_proposal_ids


def create_music_apply_batch(
    *,
    db_path: Optional[Path] = None,
    items: Optional[list[dict[str, Any]]] = None,
    finding_ids: Optional[list[int]] = None,
    proposal_ids: Optional[list[int]] = None,
    description: Optional[str] = None,
    relocate_files: bool = False,
    strip_mb_ids: bool = True,
    trigger_jellyfin_refresh_flag: bool = True,
    music_root: Optional[Path] = None,
    roots: Optional[list[tuple[str, Path]]] = None,
) -> tuple[int, str, list[dict[str, Any]], list[int], list[int]]:
    """
    Create a `music_rollback_batches` record (`status='in_progress'`) and resolve work items
    before mutating any file on disk.
    """
    init_db(db_path)
    with db_session(db_path) as read_conn:
        work_items, resolved_fids, resolved_pids = _resolve_music_apply_work_items(
            read_conn,
            items=items,
            finding_ids=finding_ids,
            proposal_ids=proposal_ids,
        )

    if not work_items:
        raise ValueError("No eligible tracks, audit findings, or approved proposals found to apply")

    # Verify at least one path resolves within allowed music roots up front
    allowed_roots = _resolve_music_allowed_roots(music_root=music_root, roots=roots)
    for work in work_items:
        ensure_within_roots(Path(work["path"]), allowed_roots)
        if relocate_files and work.get("target_path"):
            ensure_within_roots(Path(work["target_path"]), allowed_roots)

    now = _utc_now()
    job_id = f"mm-music-{uuid.uuid4().hex[:12]}"
    desc = (description or "").strip() or (
        f"Music apply batch ({len(work_items)} track{'s' if len(work_items) != 1 else ''})"
    )

    with db_write_session(db_path) as write_conn:
        cur = write_conn.execute(
            """
            INSERT INTO music_rollback_batches (
                status, created_at, started_at, description, job_id,
                relocate_files, total_items, processed_items,
                succeeded_items, skipped_items, failed_items,
                trigger_jellyfin_refresh, finding_ids_json, proposal_ids_json, notes
            ) VALUES ('in_progress', ?, ?, ?, ?, ?, ?, 0, 0, 0, 0, ?, ?, ?, ?)
            """,
            (
                now,
                now,
                desc,
                job_id,
                1 if relocate_files else 0,
                len(work_items),
                1 if trigger_jellyfin_refresh_flag else 0,
                json.dumps(resolved_fids),
                json.dumps(resolved_pids),
                desc,
            ),
        )
        batch_id = int(cur.lastrowid)

    return batch_id, job_id, work_items, resolved_fids, resolved_pids


def execute_music_apply_batch(
    batch_id: int,
    work_items: list[dict[str, Any]],
    *,
    db_path: Optional[Path] = None,
    relocate_files: bool = False,
    strip_mb_ids: bool = True,
    trigger_jellyfin_refresh_flag: bool = True,
    finding_ids: Optional[list[int]] = None,
    proposal_ids: Optional[list[int]] = None,
    music_root: Optional[Path] = None,
    roots: Optional[list[tuple[str, Path]]] = None,
    jellyfin_client: Optional[Any] = None,
) -> dict[str, Any]:
    """
    Execute an already-registered `music_rollback_batches` apply job with:
      1. Mandatory pre-write tag snapshot (including MusicBrainz IDs & bounded header bytes)
         persisted to `music_rollback_items` BEFORE touching each file.
      2. Per-file fault isolation (`try/except`) so one bad file never aborts a batch.
      3. Chunked SQLite WAL `BEGIN IMMEDIATE` catalog synchronization (`<= 400` IDs/query).
      4. Control4 SMB dirty counter increment & automatic Jellyfin Music FullRefresh when configured.
    """
    allowed_roots = _resolve_music_allowed_roots(music_root=music_root, roots=roots)
    processed = 0
    succeeded = 0
    skipped = 0
    failed = 0

    track_db_updates: list[dict[str, Any]] = []
    pending_dir_cleanup: list[Path] = []

    for work in work_items:
        executed_at = _utc_now()
        raw_path = Path(str(work["path"]))
        applied_tags = dict(work.get("tags") or {})
        track_id = work.get("track_id")
        finding_id = work.get("finding_id")
        proposal_id = work.get("proposal_id")
        target_path_str = work.get("target_path")

        rb_item_id: Optional[int] = None
        snapshot: dict[str, Any] = {}

        try:
            resolved_src = ensure_within_roots(raw_path, allowed_roots)

            # Reject AppleDouble files cleanly without failing batch
            if is_appledouble_path(resolved_src):
                with db_write_session(db_path) as wconn:
                    wconn.execute(
                        """
                        INSERT INTO music_rollback_items (
                            batch_id, track_id, finding_id, proposal_id,
                            original_path, new_path, original_tags_json, applied_tags_json,
                            stripped_mb_ids_json, writer_status, file_moved,
                            status, error_message, executed_at
                        ) VALUES (?, ?, ?, ?, ?, ?, '{}', ?, '{}', 'skipped_appledouble', 0, 'skipped', ?, ?)
                        """,
                        (
                            batch_id,
                            track_id,
                            finding_id,
                            proposal_id,
                            resolved_src.as_posix(),
                            resolved_src.as_posix(),
                            json.dumps(applied_tags),
                            "Skipped macOS AppleDouble file",
                            executed_at,
                        ),
                    )
                    skipped += 1
                    processed += 1
                    wconn.execute(
                        """
                        UPDATE music_rollback_batches
                        SET processed_items = ?, succeeded_items = ?, skipped_items = ?, failed_items = ?
                        WHERE id = ?
                        """,
                        (processed, succeeded, skipped, failed, batch_id),
                    )
                continue

            # 1. MANDATORY PRE-WRITE SNAPSHOT persisted BEFORE mutating audio file
            snapshot = read_audio_tags_snapshot(resolved_src)
            with db_write_session(db_path) as wconn:
                cur = wconn.execute(
                    """
                    INSERT INTO music_rollback_items (
                        batch_id, track_id, finding_id, proposal_id,
                        original_path, new_path, original_tags_json, applied_tags_json,
                        stripped_mb_ids_json, writer_status, file_moved,
                        status, executed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}', 'pending', 0, 'in_progress', ?)
                    """,
                    (
                        batch_id,
                        track_id,
                        finding_id,
                        proposal_id,
                        resolved_src.as_posix(),
                        resolved_src.as_posix(),
                        json.dumps(snapshot),
                        json.dumps(applied_tags),
                        executed_at,
                    ),
                )
                rb_item_id = int(cur.lastrowid)

            # 2. SAFE MULTI-FORMAT TAG WRITE (ID3v2.3 / Vorbis uppercase / MP4 + MBID strip + magic guard)
            write_res = safe_write_audio_tags(
                resolved_src,
                applied_tags,
                strip_mb_ids=strip_mb_ids,
            )

            if write_res.status.startswith("skipped"):
                skipped += 1
                processed += 1
                with db_write_session(db_path) as wconn:
                    wconn.execute(
                        """
                        UPDATE music_rollback_items
                        SET writer_status = ?, status = 'skipped', error_message = ?
                        WHERE id = ?
                        """,
                        (write_res.status, write_res.message, rb_item_id),
                    )
                    wconn.execute(
                        """
                        UPDATE music_rollback_batches
                        SET processed_items = ?, succeeded_items = ?, skipped_items = ?, failed_items = ?
                        WHERE id = ?
                        """,
                        (processed, succeeded, skipped, failed, batch_id),
                    )
                continue

            if not write_res.ok:
                failed += 1
                processed += 1
                with db_write_session(db_path) as wconn:
                    wconn.execute(
                        """
                        UPDATE music_rollback_items
                        SET writer_status = 'error', status = 'error', error_message = ?
                        WHERE id = ?
                        """,
                        (write_res.error or "Tag write failed", rb_item_id),
                    )
                    wconn.execute(
                        """
                        UPDATE music_rollback_batches
                        SET processed_items = ?, succeeded_items = ?, skipped_items = ?, failed_items = ?
                        WHERE id = ?
                        """,
                        (processed, succeeded, skipped, failed, batch_id),
                    )
                continue

            # 3. OPTIONAL ATOMIC FILE RENAME / MOVE (strictly opt-in; relocate_files defaults to False)
            final_path = resolved_src
            file_moved = False
            if relocate_files and target_path_str:
                dst_candidate = ensure_within_roots(Path(target_path_str), allowed_roots)
                if dst_candidate != resolved_src:
                    final_path = move_file_atomic(resolved_src, dst_candidate, allowed_roots)
                    file_moved = final_path != resolved_src
                    if file_moved and final_path.parent.resolve() != resolved_src.parent.resolve():
                        pending_dir_cleanup.append(resolved_src.parent.resolve())

            refreshed_snap = read_audio_tags_snapshot(final_path)
            st = final_path.stat()
            succeeded += 1
            processed += 1

            with db_write_session(db_path) as wconn:
                wconn.execute(
                    """
                    UPDATE music_rollback_items
                    SET new_path = ?, stripped_mb_ids_json = ?, writer_status = ?,
                        file_moved = ?, status = 'completed', error_message = NULL
                    WHERE id = ?
                    """,
                    (
                        final_path.as_posix(),
                        json.dumps(write_res.stripped_mb_ids),
                        write_res.status,
                        1 if file_moved else 0,
                        rb_item_id,
                    ),
                )
                wconn.execute(
                    """
                    UPDATE music_rollback_batches
                    SET processed_items = ?, succeeded_items = ?, skipped_items = ?, failed_items = ?
                    WHERE id = ?
                    """,
                    (processed, succeeded, skipped, failed, batch_id),
                )

            track_db_updates.append(
                {
                    "orig_path": resolved_src.as_posix(),
                    "new_path": final_path.as_posix(),
                    "filename": final_path.name,
                    "artist": refreshed_snap.get("artist"),
                    "album_artist": refreshed_snap.get("album_artist"),
                    "album": refreshed_snap.get("album"),
                    "title": refreshed_snap.get("title"),
                    "track_no": refreshed_snap.get("track_no"),
                    "disc_no": refreshed_snap.get("disc_no"),
                    "year": refreshed_snap.get("year"),
                    "mtime": float(st.st_mtime),
                    "file_size": int(st.st_size),
                }
            )
        except Exception as exc:
            failed += 1
            processed += 1
            with db_write_session(db_path) as wconn:
                if rb_item_id is not None:
                    wconn.execute(
                        """
                        UPDATE music_rollback_items
                        SET writer_status = 'error', status = 'error', error_message = ?
                        WHERE id = ?
                        """,
                        (str(exc), rb_item_id),
                    )
                else:
                    wconn.execute(
                        """
                        INSERT INTO music_rollback_items (
                            batch_id, track_id, finding_id, proposal_id,
                            original_path, new_path, original_tags_json, applied_tags_json,
                            stripped_mb_ids_json, writer_status, file_moved,
                            status, error_message, executed_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}', 'error', 0, 'error', ?, ?)
                        """,
                        (
                            batch_id,
                            track_id,
                            finding_id,
                            proposal_id,
                            raw_path.as_posix(),
                            raw_path.as_posix(),
                            json.dumps(snapshot),
                            json.dumps(applied_tags),
                            str(exc),
                            executed_at,
                        ),
                    )
                wconn.execute(
                    """
                    UPDATE music_rollback_batches
                    SET processed_items = ?, succeeded_items = ?, skipped_items = ?, failed_items = ?
                    WHERE id = ?
                    """,
                    (processed, succeeded, skipped, failed, batch_id),
                )

    # Prune newly emptied directories if files were relocated
    for src_dir in pending_dir_cleanup:
        stop_root = next((r for r in allowed_roots if src_dir == r or r in src_dir.parents), None)
        if stop_root is not None:
            prune_empty_directories(src_dir, stop_root)

    # 4. CHUNKED SQLITE WAL BEGIN IMMEDIATE CATALOG SYNC (<= 400 IDs per query)
    completed_at = _utc_now()
    for upd_chunk in chunk_ids(track_db_updates):
        with db_write_session(db_path) as wconn:
            for upd in upd_chunk:
                wconn.execute(
                    """
                    UPDATE music_tracks
                    SET path = ?, filename = ?, artist = ?, album_artist = ?,
                        album = ?, title = ?, track_no = ?, disc_no = ?, year = ?,
                        mtime = ?, file_size = ?
                    WHERE path = ?
                    """,
                    (
                        upd["new_path"],
                        upd["filename"],
                        upd["artist"],
                        upd["album_artist"],
                        upd["album"],
                        upd["title"],
                        upd["track_no"],
                        upd["disc_no"],
                        upd["year"],
                        upd["mtime"],
                        upd["file_size"],
                        upd["orig_path"],
                    ),
                )
                wconn.execute(
                    """
                    UPDATE tracks
                    SET path = ?, folder_path = ?, artist = ?, album_artist = ?,
                        album = ?, title = ?, track_no = ?, disc_no = ?, year = ?,
                        mtime = ?, file_size = ?
                    WHERE path = ?
                    """,
                    (
                        upd["new_path"],
                        Path(upd["new_path"]).parent.as_posix(),
                        upd["artist"],
                        upd["album_artist"],
                        upd["album"],
                        upd["title"],
                        upd["track_no"],
                        upd["disc_no"],
                        upd["year"],
                        upd["mtime"],
                        upd["file_size"],
                        upd["orig_path"],
                    ),
                )

    if succeeded > 0 and finding_ids:
        for fid_chunk in chunk_ids(finding_ids):
            placeholders = ",".join("?" for _ in fid_chunk)
            with db_write_session(db_path) as wconn:
                wconn.execute(
                    f"""
                    UPDATE music_audit_findings
                    SET status = 'resolved', resolved_at = ?
                    WHERE id IN ({placeholders})
                    """,
                    [completed_at, *fid_chunk],
                )

    if succeeded > 0 and proposal_ids:
        for pid_chunk in chunk_ids(proposal_ids):
            placeholders = ",".join("?" for _ in pid_chunk)
            with db_write_session(db_path) as wconn:
                wconn.execute(
                    f"""
                    UPDATE proposals
                    SET status = 'applied', updated_at = ?
                    WHERE id IN ({placeholders})
                    """,
                    [completed_at, *pid_chunk],
                )

    # 5. MARK CONTROL4 DIRTY & AUTO-TRIGGER JELLYFIN MUSIC FULLREFRESH (when configured)
    jf_status = "skipped"
    if succeeded > 0:
        increment_control4_dirty(db_path=db_path, delta=succeeded)
        if trigger_jellyfin_refresh_flag:
            jf_url = os.environ.get("JELLYFIN_URL", "").strip()
            jf_key = os.environ.get("JELLYFIN_API_KEY", "").strip()
            if jf_url and jf_key:
                try:
                    trigger_jellyfin_refresh(
                        scope="music",
                        client=jellyfin_client,
                        db_path=db_path,
                    )
                    jf_status = "triggered"
                except Exception as jf_exc:
                    jf_status = f"error: {jf_exc}"
            else:
                jf_status = "unconfigured"

    if failed == 0 and (succeeded > 0 or skipped > 0):
        final_status = "completed"
    elif failed > 0 and (succeeded > 0 or skipped > 0):
        final_status = "completed_with_errors"
    else:
        final_status = "failed"

    err_summary = f"{failed} track(s) failed during apply" if failed > 0 else None
    with db_write_session(db_path) as wconn:
        wconn.execute(
            """
            UPDATE music_rollback_batches
            SET status = ?, completed_at = ?, processed_items = ?,
                succeeded_items = ?, skipped_items = ?, failed_items = ?,
                jellyfin_refresh_status = ?, error_message = ?
            WHERE id = ?
            """,
            (
                final_status,
                completed_at,
                processed,
                succeeded,
                skipped,
                failed,
                jf_status,
                err_summary,
                batch_id,
            ),
        )

    result = get_music_rollback_batch(db_path=db_path, batch_id=batch_id, include_items=True)
    assert result is not None
    return result


def _run_music_apply_worker_safe(batch_id: int, work_items: list[dict[str, Any]], **kwargs: Any) -> None:
    import traceback as _tb
    try:
        execute_music_apply_batch(batch_id, work_items, **kwargs)
    except Exception as _exc:
        print(f"[MM] Music apply batch #{batch_id} crashed: {_exc}", flush=True)
        _tb.print_exc()
        try:
            _db = kwargs.get("db_path")
            with db_write_session(_db) as _wconn:
                _wconn.execute(
                    "UPDATE music_rollback_batches SET status='failed', completed_at=? WHERE id=? AND status IN ('in_progress','queued','running')",
                    (_utc_now(), batch_id),
                )
        except Exception:
            pass

def start_music_apply_job(
    *,
    db_path: Optional[Path] = None,
    items: Optional[list[dict[str, Any]]] = None,
    finding_ids: Optional[list[int]] = None,
    proposal_ids: Optional[list[int]] = None,
    description: Optional[str] = None,
    relocate_files: bool = False,
    strip_mb_ids: bool = True,
    trigger_jellyfin_refresh_flag: bool = True,
    wait: bool = False,
    music_root: Optional[Path] = None,
    roots: Optional[list[tuple[str, Path]]] = None,
    jellyfin_client: Optional[Any] = None,
) -> dict[str, Any]:
    """
    Entry point for `POST /api/music/apply`:
      - Creates rollback batch & `job_id` immediately (`status='in_progress'`).
      - When `wait=True`, executes synchronously and returns completed batch record.
      - When `wait=False`, launches a background worker thread and returns live job handle
        pollable via `GET /api/music/jobs/{job_id}`.
    """
    batch_id, _job_id, work_items, resolved_fids, resolved_pids = create_music_apply_batch(
        db_path=db_path,
        items=items,
        finding_ids=finding_ids,
        proposal_ids=proposal_ids,
        description=description,
        relocate_files=relocate_files,
        strip_mb_ids=strip_mb_ids,
        trigger_jellyfin_refresh_flag=trigger_jellyfin_refresh_flag,
        music_root=music_root,
        roots=roots,
    )

    if wait:
        return execute_music_apply_batch(
            batch_id,
            work_items,
            db_path=db_path,
            relocate_files=relocate_files,
            strip_mb_ids=strip_mb_ids,
            trigger_jellyfin_refresh_flag=trigger_jellyfin_refresh_flag,
            finding_ids=resolved_fids,
            proposal_ids=resolved_pids,
            music_root=music_root,
            roots=roots,
            jellyfin_client=jellyfin_client,
        )

    worker = threading.Thread(
        target=_run_music_apply_worker_safe,
        args=(batch_id, work_items),
        kwargs={
            "db_path": db_path,
            "relocate_files": relocate_files,
            "strip_mb_ids": strip_mb_ids,
            "trigger_jellyfin_refresh_flag": trigger_jellyfin_refresh_flag,
            "finding_ids": resolved_fids,
            "proposal_ids": resolved_pids,
            "music_root": music_root,
            "roots": roots,
            "jellyfin_client": jellyfin_client,
        },
        name=f"mm-music-apply-{batch_id}",
        daemon=True,
    )
    worker.start()

    initial = get_music_rollback_batch(db_path=db_path, batch_id=batch_id, include_items=False)
    assert initial is not None
    return initial


def list_music_rollback_batches(
    *,
    db_path: Optional[Path] = None,
    limit: int = 50,
) -> dict[str, Any]:
    init_db(db_path)
    capped = max(1, min(int(limit), 200))
    with db_session(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM music_rollback_batches ORDER BY id DESC LIMIT ?",
            (capped,),
        ).fetchall()
        total = int(
            conn.execute("SELECT COUNT(*) FROM music_rollback_batches").fetchone()[0]
        )
    batches = [_row_to_music_rollback_batch(r) for r in rows]
    return {"items": batches, "total": total}


def get_music_rollback_batch(
    *,
    db_path: Optional[Path] = None,
    batch_id: Optional[int] = None,
    job_id: Optional[str] = None,
    include_items: bool = True,
) -> Optional[dict[str, Any]]:
    init_db(db_path)
    with db_session(db_path) as conn:
        if batch_id is not None:
            row = conn.execute(
                "SELECT * FROM music_rollback_batches WHERE id = ?",
                (int(batch_id),),
            ).fetchone()
        elif job_id:
            row = conn.execute(
                "SELECT * FROM music_rollback_batches WHERE job_id = ?",
                (str(job_id),),
            ).fetchone()
        else:
            return None

        if row is None:
            return None

        items: list[dict[str, Any]] = []
        if include_items:
            item_rows = conn.execute(
                "SELECT * FROM music_rollback_items WHERE batch_id = ? ORDER BY id ASC",
                (int(row["id"]),),
            ).fetchall()
            items = [_row_to_music_rollback_item(ir) for ir in item_rows]

    return _row_to_music_rollback_batch(row, items)


def rollback_music_batch(
    batch_id: int,
    *,
    db_path: Optional[Path] = None,
    music_root: Optional[Path] = None,
    roots: Optional[list[tuple[str, Path]]] = None,
) -> Optional[dict[str, Any]]:
    """
    Atomically revert a `music_rollback_batches` batch in reverse chronological order:
      1. Reverse any file renames/moves inside confined music roots.
      2. Restore exact pre-write tags (including stripped MusicBrainz IDs & byte-exact
         tag headers whenever the audio payload is intact).
      3. Sync `music_tracks` and reopen resolved findings/proposals via chunked
         SQLite WAL `BEGIN IMMEDIATE` updates (`<= 400` IDs/query).
      4. Mark batch `rolled_back` and increment Control4 dirty count.
    """
    init_db(db_path)
    with db_session(db_path) as conn:
        batch_row = conn.execute(
            "SELECT * FROM music_rollback_batches WHERE id = ?",
            (int(batch_id),),
        ).fetchone()
        if batch_row is None:
            return None
        if str(batch_row["status"]) == "rolled_back":
            raise ValueError(f"Music rollback batch #{batch_id} has already been rolled back")
        item_rows = conn.execute(
            "SELECT * FROM music_rollback_items WHERE batch_id = ? ORDER BY id DESC",
            (int(batch_id),),
        ).fetchall()

    allowed_roots = _resolve_music_allowed_roots(music_root=music_root, roots=roots)
    now = _utc_now()
    restored = 0
    failed_restores = 0
    restored_files_moved = 0
    dirs_to_prune: list[Path] = []
    restored_item_ids: list[int] = []
    failed_item_updates: list[tuple[int, str]] = []
    track_restores: list[dict[str, Any]] = []

    for ir in item_rows:
        item_id = int(ir["id"])
        if str(ir["status"]) != "completed":
            continue

        orig_path = Path(str(ir["original_path"]))
        new_path = Path(str(ir["new_path"]))
        orig_snapshot = json.loads(ir["original_tags_json"] or "{}")

        try:
            cur_resolved = ensure_within_roots(new_path, allowed_roots)
            orig_resolved = ensure_within_roots(orig_path, allowed_roots)

            # 1. Reverse any file rename / move
            if cur_resolved != orig_resolved:
                moved_back = move_file_atomic(
                    cur_resolved,
                    orig_resolved,
                    allowed_roots,
                    allow_overwrite_exact=True,
                )
                restored_files_moved += 1
                dirs_to_prune.append(cur_resolved.parent.resolve())
            else:
                moved_back = cur_resolved

            # 2. Restore exact pre-write tags (byte-for-byte header + stripped MBIDs)
            restore_res = restore_audio_tags_snapshot(moved_back, orig_snapshot)
            if not restore_res.ok:
                raise RuntimeError(restore_res.error or f"Tag restoration failed for {moved_back}")

            refreshed_snap = read_audio_tags_snapshot(moved_back)
            st = moved_back.stat()
            restored_item_ids.append(item_id)
            track_restores.append(
                {
                    "lookup_path": new_path.as_posix(),
                    "orig_path": moved_back.as_posix(),
                    "filename": moved_back.name,
                    "artist": refreshed_snap.get("artist"),
                    "album_artist": refreshed_snap.get("album_artist"),
                    "album": refreshed_snap.get("album"),
                    "title": refreshed_snap.get("title"),
                    "track_no": refreshed_snap.get("track_no"),
                    "disc_no": refreshed_snap.get("disc_no"),
                    "year": refreshed_snap.get("year"),
                    "mtime": float(st.st_mtime),
                    "file_size": int(st.st_size),
                }
            )
            restored += 1
        except Exception as exc:
            failed_restores += 1
            failed_item_updates.append((item_id, str(exc)))

    # Prune newly emptied destination directories strictly below music root
    for d in dirs_to_prune:
        stop_root = next((r for r in allowed_roots if d == r or r in d.parents), None)
        if stop_root is not None:
            prune_empty_directories(d, stop_root)

    # Chunked BEGIN IMMEDIATE updates for rollback items & music_tracks
    for id_chunk in chunk_ids(restored_item_ids):
        placeholders = ",".join("?" for _ in id_chunk)
        with db_write_session(db_path) as wconn:
            wconn.execute(
                f"""
                UPDATE music_rollback_items
                SET status = 'rolled_back', rolled_back_at = ?, error_message = NULL
                WHERE id IN ({placeholders})
                """,
                [now, *id_chunk],
            )

    for fail_chunk in chunk_ids(failed_item_updates):
        with db_write_session(db_path) as wconn:
            for item_id, err_msg in fail_chunk:
                wconn.execute(
                    """
                    UPDATE music_rollback_items
                    SET status = 'rollback_failed', error_message = ?
                    WHERE id = ?
                    """,
                    (err_msg, item_id),
                )

    for tr_chunk in chunk_ids(track_restores):
        with db_write_session(db_path) as wconn:
            for tr in tr_chunk:
                wconn.execute(
                    """
                    UPDATE music_tracks
                    SET path = ?, filename = ?, artist = ?, album_artist = ?,
                        album = ?, title = ?, track_no = ?, disc_no = ?, year = ?,
                        mtime = ?, file_size = ?
                    WHERE path = ?
                    """,
                    (
                        tr["orig_path"],
                        tr["filename"],
                        tr["artist"],
                        tr["album_artist"],
                        tr["album"],
                        tr["title"],
                        tr["track_no"],
                        tr["disc_no"],
                        tr["year"],
                        tr["mtime"],
                        tr["file_size"],
                        tr["lookup_path"],
                    ),
                )
                wconn.execute(
                    """
                    UPDATE tracks
                    SET path = ?, folder_path = ?, artist = ?, album_artist = ?,
                        album = ?, title = ?, track_no = ?, disc_no = ?, year = ?,
                        mtime = ?, file_size = ?
                    WHERE path = ?
                    """,
                    (
                        tr["orig_path"],
                        Path(tr["orig_path"]).parent.as_posix(),
                        tr["artist"],
                        tr["album_artist"],
                        tr["album"],
                        tr["title"],
                        tr["track_no"],
                        tr["disc_no"],
                        tr["year"],
                        tr["mtime"],
                        tr["file_size"],
                        tr["lookup_path"],
                    ),
                )

    # Reopen resolved audit findings & proposals if rollback completed cleanly
    batch_keys = set(batch_row.keys())
    fids = json.loads(batch_row["finding_ids_json"] or "[]") if "finding_ids_json" in batch_keys else []
    pids = json.loads(batch_row["proposal_ids_json"] or "[]") if "proposal_ids_json" in batch_keys else []
    reopened_findings = 0
    reopened_proposals = 0

    if failed_restores == 0 and fids:
        for fid_chunk in chunk_ids([int(x) for x in fids]):
            placeholders = ",".join("?" for _ in fid_chunk)
            with db_write_session(db_path) as wconn:
                cur = wconn.execute(
                    f"""
                    UPDATE music_audit_findings
                    SET status = 'open', resolved_at = NULL
                    WHERE status = 'resolved' AND id IN ({placeholders})
                    """,
                    fid_chunk,
                )
                reopened_findings += int(cur.rowcount or 0)

    if failed_restores == 0 and pids:
        for pid_chunk in chunk_ids([int(x) for x in pids]):
            placeholders = ",".join("?" for _ in pid_chunk)
            with db_write_session(db_path) as wconn:
                cur = wconn.execute(
                    f"""
                    UPDATE proposals
                    SET status = 'approved', updated_at = ?
                    WHERE status = 'applied' AND id IN ({placeholders})
                    """,
                    [now, *pid_chunk],
                )
                reopened_proposals += int(cur.rowcount or 0)

    if restored > 0:
        increment_control4_dirty(db_path=db_path, delta=restored)

    next_status = "rolled_back" if failed_restores == 0 else "completed_with_errors"
    with db_write_session(db_path) as wconn:
        wconn.execute(
            """
            UPDATE music_rollback_batches
            SET status = ?, rolled_back_at = ?, error_message = ?
            WHERE id = ?
            """,
            (
                next_status,
                now if failed_restores == 0 else None,
                f"{failed_restores} item(s) failed to restore" if failed_restores > 0 else None,
                int(batch_id),
            ),
        )

    updated = get_music_rollback_batch(db_path=db_path, batch_id=int(batch_id), include_items=True)
    assert updated is not None
    return {
        "batch": updated,
        "restored_items": restored,
        "failed_restorations": failed_restores,
        "restored_moves_count": restored_files_moved,
        "reopened_findings_count": reopened_findings,
        "reopened_proposals_count": reopened_proposals,
    }

