from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .artwork import (
    get_rollback_art_dir,
    inspect_embedded_artwork,
    optimize_embedded_artwork,
    restore_embedded_artwork,
)
from .models import (
    ExecutionBatchListResponse,
    ExecutionBatchRecord,
    ExecutionPreflightResponse,
    PreflightProposalSummary,
    RollbackBatchResponse,
    RollbackItemRecord,
)
from .scanner import extract_tags_readonly, parse_configured_roots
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


def execute_approved_batch(
    conn: sqlite3.Connection,
    *,
    proposal_ids: Optional[list[int]] = None,
    optimize_artwork: bool = True,
    mirror_control4: bool = False,
    relocate_files: bool = True,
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

    succeeded = 0
    failed = 0
    art_opt_count = 0
    art_bytes_saved = 0
    mirrored_count = 0
    mirrored_c4_paths: set[str] = set()
    pending_dir_cleanup: list[tuple[Path, Path, int]] = []  # (src_dir, dst_dir, rollback_item_id)

    for work in work_items:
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
        placeholders = ",".join("?" for _ in selected_proposal_ids)
        conn.execute(
            f"UPDATE proposals SET status = 'applied', updated_at = ? WHERE id IN ({placeholders})",
            [completed_at, *selected_proposal_ids],
        )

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

            # 3. Restore exact original embedded tags
            restore_fields = {
                "artist": orig_tags.get("artist"),
                "album_artist": orig_tags.get("album_artist"),
                "album": orig_tags.get("album"),
                "title": orig_tags.get("title"),
                "track_no": orig_tags.get("track_no"),
                "disc_no": orig_tags.get("disc_no"),
                "year": orig_tags.get("year"),
            }
            write_audio_tags(moved_back, restore_fields)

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
        placeholders = ",".join("?" for _ in proposal_ids)
        cur = conn.execute(
            f"UPDATE proposals SET status = 'approved', updated_at = ? WHERE status = 'applied' AND id IN ({placeholders})",
            [now, *proposal_ids],
        )
        reopened = int(cur.rowcount or 0)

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
