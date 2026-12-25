from __future__ import annotations

import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator, Sequence, TypeVar

from .config import resolve_db_path

DEFAULT_DB_PATH = "/data/media_medic.db"
LEGACY_DB_FILENAME = "music_curator.db"
SQLITE_IN_CLAUSE_CHUNK_SIZE = 400

T = TypeVar("T")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_db_path() -> Path:
    return resolve_db_path()


def ensure_db_parent(db_path: Path) -> None:
    if str(db_path) != ":memory:":
        db_path.parent.mkdir(parents=True, exist_ok=True)


def auto_migrate_legacy_db(db_path: Path) -> bool:
    """
    If targeting /data/media_medic.db (or any media_medic.db) and it does not exist yet
    while a sibling legacy music_curator.db is present, copy it safely via SQLite backup
    so WAL state is preserved cleanly without modifying the legacy file.
    """
    if str(db_path) == ":memory:":
        return False
    if db_path.exists() or db_path.name != "media_medic.db":
        return False
    legacy_path = db_path.parent / LEGACY_DB_FILENAME
    if not legacy_path.is_file():
        return False

    ensure_db_parent(db_path)
    tmp_target = db_path.with_suffix(".db.migrating")
    try:
        src = sqlite3.connect(str(legacy_path), timeout=15.0)
        dst = sqlite3.connect(str(tmp_target), timeout=15.0)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        shutil.move(str(tmp_target), str(db_path))
        return True
    except Exception:
        if tmp_target.exists():
            try:
                tmp_target.unlink()
            except OSError:
                pass
        return False


def chunk_ids(items: Sequence[T] | Iterable[T], chunk_size: int = SQLITE_IN_CLAUSE_CHUNK_SIZE) -> Iterator[list[T]]:
    """Yield slices of at most 400 items for safe SQLite IN (...) parameterized queries."""
    size = max(1, min(int(chunk_size), SQLITE_IN_CLAUSE_CHUNK_SIZE))
    buf: list[T] = []
    for item in items:
        buf.append(item)
        if len(buf) >= size:
            yield buf
            buf = []
    if buf:
        yield buf


def connect_db(db_path: Path | None = None, *, autocommit_mode: bool = False) -> sqlite3.Connection:
    target = db_path or get_db_path()
    ensure_db_parent(target)
    auto_migrate_legacy_db(target)
    isolation_level = None if autocommit_mode else ""
    conn = sqlite3.connect(
        str(target),
        timeout=15.0,
        isolation_level=isolation_level,
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=15000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


@contextmanager
def db_session(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Standard connection context manager with WAL + busy_timeout=15000 + FK enforcement."""
    conn = connect_db(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def db_write_session(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Explicit BEGIN IMMEDIATE write transaction to prevent WAL write lock contention."""
    conn = connect_db(db_path, autocommit_mode=True)
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def _migration_001_legacy_music_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS scan_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            status TEXT NOT NULL,
            started_at TEXT NOT NULL,
            completed_at TEXT,
            total_files INTEGER NOT NULL DEFAULT 0,
            scanned_files INTEGER NOT NULL DEFAULT 0,
            current_root TEXT,
            error_message TEXT
        );

        CREATE TABLE IF NOT EXISTS tracks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scan_run_id INTEGER NOT NULL,
            path TEXT NOT NULL UNIQUE,
            library_root TEXT NOT NULL,
            folder_path TEXT NOT NULL,
            format TEXT NOT NULL,
            artist TEXT,
            album_artist TEXT,
            album TEXT,
            title TEXT,
            track_no INTEGER,
            disc_no INTEGER,
            year INTEGER,
            bitrate INTEGER,
            mtime REAL NOT NULL,
            file_size INTEGER NOT NULL,
            FOREIGN KEY (scan_run_id) REFERENCES scan_runs(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS audit_issues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scan_run_id INTEGER NOT NULL,
            issue_type TEXT NOT NULL,
            entity_key TEXT NOT NULL,
            display_name TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'warning',
            summary TEXT NOT NULL,
            details_json TEXT NOT NULL,
            FOREIGN KEY (scan_run_id) REFERENCES scan_runs(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS canonical_artists (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            canonical_name TEXT NOT NULL UNIQUE,
            normalized_key TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS artist_aliases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            canonical_artist_id INTEGER NOT NULL,
            alias_name TEXT NOT NULL UNIQUE,
            normalized_alias TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'user',
            created_at TEXT NOT NULL,
            FOREIGN KEY (canonical_artist_id) REFERENCES canonical_artists(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS proposals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scan_run_id INTEGER,
            kind TEXT NOT NULL,
            entity_key TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            summary TEXT NOT NULL,
            confidence_score REAL NOT NULL DEFAULT 90.0,
            provenance_chips_json TEXT NOT NULL DEFAULT '[]',
            target_album_artist TEXT,
            target_album TEXT,
            target_year INTEGER,
            batch_eligible INTEGER NOT NULL DEFAULT 0,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (scan_run_id) REFERENCES scan_runs(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS proposal_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proposal_id INTEGER NOT NULL,
            track_id INTEGER,
            library_root TEXT NOT NULL,
            current_path TEXT NOT NULL,
            proposed_path TEXT NOT NULL,
            current_artist TEXT,
            proposed_artist TEXT,
            current_album_artist TEXT,
            proposed_album_artist TEXT,
            current_album TEXT,
            proposed_album TEXT,
            current_title TEXT,
            proposed_title TEXT,
            current_year INTEGER,
            proposed_year INTEGER,
            current_disc_no INTEGER,
            proposed_disc_no INTEGER,
            current_track_no INTEGER,
            proposed_track_no INTEGER,
            changed_fields_json TEXT NOT NULL DEFAULT '[]',
            FOREIGN KEY (proposal_id) REFERENCES proposals(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS execution_batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            status TEXT NOT NULL DEFAULT 'running',
            started_at TEXT NOT NULL,
            completed_at TEXT,
            rolled_back_at TEXT,
            optimize_artwork INTEGER NOT NULL DEFAULT 1,
            mirror_control4 INTEGER NOT NULL DEFAULT 0,
            relocate_files INTEGER NOT NULL DEFAULT 0,
            total_items INTEGER NOT NULL DEFAULT 0,
            succeeded_items INTEGER NOT NULL DEFAULT 0,
            failed_items INTEGER NOT NULL DEFAULT 0,
            artwork_optimized_count INTEGER NOT NULL DEFAULT 0,
            artwork_bytes_saved INTEGER NOT NULL DEFAULT 0,
            mirrored_items_count INTEGER NOT NULL DEFAULT 0,
            proposal_ids_json TEXT NOT NULL DEFAULT '[]',
            error_message TEXT
        );

        CREATE TABLE IF NOT EXISTS rollback_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id INTEGER NOT NULL,
            proposal_id INTEGER,
            proposal_item_id INTEGER,
            library_root TEXT NOT NULL,
            is_control4_mirror INTEGER NOT NULL DEFAULT 0,
            original_path TEXT NOT NULL,
            new_path TEXT NOT NULL,
            original_tags_json TEXT NOT NULL,
            applied_tags_json TEXT NOT NULL DEFAULT '{}',
            artwork_backup_path TEXT,
            artwork_original_mime TEXT,
            artwork_original_bytes INTEGER NOT NULL DEFAULT 0,
            artwork_new_bytes INTEGER NOT NULL DEFAULT 0,
            sidecar_moves_json TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'completed',
            error_message TEXT,
            executed_at TEXT NOT NULL,
            rolled_back_at TEXT,
            FOREIGN KEY (batch_id) REFERENCES execution_batches(id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_tracks_scan_run ON tracks(scan_run_id);
        CREATE INDEX IF NOT EXISTS idx_tracks_library_root ON tracks(library_root);
        CREATE INDEX IF NOT EXISTS idx_tracks_album ON tracks(album);
        CREATE INDEX IF NOT EXISTS idx_tracks_album_artist ON tracks(album_artist);
        CREATE INDEX IF NOT EXISTS idx_tracks_artist ON tracks(artist);
        CREATE INDEX IF NOT EXISTS idx_tracks_folder ON tracks(folder_path);
        CREATE INDEX IF NOT EXISTS idx_audit_issues_run_type ON audit_issues(scan_run_id, issue_type);
        CREATE INDEX IF NOT EXISTS idx_aliases_canonical ON artist_aliases(canonical_artist_id);
        CREATE INDEX IF NOT EXISTS idx_aliases_norm ON artist_aliases(normalized_alias);
        CREATE INDEX IF NOT EXISTS idx_proposals_status_kind ON proposals(status, kind);
        CREATE INDEX IF NOT EXISTS idx_proposals_entity ON proposals(entity_key);
        CREATE INDEX IF NOT EXISTS idx_proposal_items_proposal ON proposal_items(proposal_id);
        CREATE INDEX IF NOT EXISTS idx_rollback_items_batch ON rollback_items(batch_id);
        CREATE INDEX IF NOT EXISTS idx_execution_batches_status ON execution_batches(status);
        """
    )


def _migration_002_media_medic_unified_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        -- Music Domain: Folder Sovereignty, Tracks, Auditor & Rollback Ledger (Passes 1-3)
        CREATE TABLE IF NOT EXISTS music_folders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rel_path TEXT NOT NULL UNIQUE,
            abs_path TEXT NOT NULL,
            folder_name TEXT NOT NULL,
            parent_rel_path TEXT,
            cluster_root_rel_path TEXT,
            role TEXT NOT NULL,
            parsed_artist TEXT,
            parsed_album TEXT,
            parsed_year INTEGER,
            catalog_id TEXT,
            disc_no INTEGER,
            direct_track_count INTEGER NOT NULL DEFAULT 0,
            total_track_count INTEGER NOT NULL DEFAULT 0,
            disc_count INTEGER NOT NULL DEFAULT 0,
            appledouble_count INTEGER NOT NULL DEFAULT 0,
            cohesion_status TEXT NOT NULL DEFAULT 'cohesive',
            cohesion_notes_json TEXT NOT NULL DEFAULT '[]',
            scanned_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS music_tracks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            folder_id INTEGER NOT NULL,
            cluster_root_rel_path TEXT,
            path TEXT NOT NULL UNIQUE,
            rel_path TEXT NOT NULL,
            filename TEXT NOT NULL,
            format TEXT NOT NULL,
            artist TEXT,
            album_artist TEXT,
            album TEXT,
            title TEXT,
            track_no INTEGER,
            disc_no INTEGER,
            year INTEGER,
            bitrate INTEGER,
            mtime REAL NOT NULL,
            file_size INTEGER NOT NULL,
            scanned_at TEXT NOT NULL,
            FOREIGN KEY (folder_id) REFERENCES music_folders(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS music_audit_findings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            folder_id INTEGER,
            track_id INTEGER,
            finding_type TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'warning',
            summary TEXT NOT NULL,
            details_json TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL,
            resolved_at TEXT,
            FOREIGN KEY (folder_id) REFERENCES music_folders(id) ON DELETE CASCADE,
            FOREIGN KEY (track_id) REFERENCES music_tracks(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS music_rollback_batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            status TEXT NOT NULL DEFAULT 'running',
            started_at TEXT NOT NULL,
            completed_at TEXT,
            rolled_back_at TEXT,
            relocate_files INTEGER NOT NULL DEFAULT 0,
            total_items INTEGER NOT NULL DEFAULT 0,
            succeeded_items INTEGER NOT NULL DEFAULT 0,
            failed_items INTEGER NOT NULL DEFAULT 0,
            notes TEXT,
            error_message TEXT
        );

        CREATE TABLE IF NOT EXISTS music_rollback_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id INTEGER NOT NULL,
            track_id INTEGER,
            original_path TEXT NOT NULL,
            new_path TEXT NOT NULL,
            original_tags_json TEXT NOT NULL DEFAULT '{}',
            applied_tags_json TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'completed',
            error_message TEXT,
            executed_at TEXT NOT NULL,
            rolled_back_at TEXT,
            FOREIGN KEY (batch_id) REFERENCES music_rollback_batches(id) ON DELETE CASCADE
        );

        -- Video & Radarr/Sonarr Domain (Passes 4-5)
        CREATE TABLE IF NOT EXISTS video_files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            library_type TEXT NOT NULL,
            path TEXT NOT NULL UNIQUE,
            rel_path TEXT NOT NULL,
            file_size INTEGER NOT NULL DEFAULT 0,
            duration_sec REAL,
            container TEXT,
            video_codec TEXT,
            roku_status TEXT NOT NULL DEFAULT 'pending',
            origin_lang TEXT,
            origin_confidence REAL NOT NULL DEFAULT 0.0,
            origin_source TEXT,
            review_required INTEGER NOT NULL DEFAULT 0,
            radarr_movie_id INTEGER,
            sonarr_series_id INTEGER,
            sonarr_episode_file_id INTEGER,
            tmdb_id INTEGER,
            tvdb_id INTEGER,
            arr_original_language TEXT,
            arr_original_title TEXT,
            arr_synced_at TEXT,
            inspected_at TEXT,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS video_streams (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            video_file_id INTEGER NOT NULL,
            stream_index INTEGER NOT NULL,
            stream_type TEXT NOT NULL,
            codec_name TEXT,
            profile TEXT,
            channels INTEGER,
            channel_layout TEXT,
            language TEXT,
            title TEXT,
            is_default INTEGER NOT NULL DEFAULT 0,
            is_forced INTEGER NOT NULL DEFAULT 0,
            is_hearing_impaired INTEGER NOT NULL DEFAULT 0,
            bitrate INTEGER,
            width INTEGER,
            height INTEGER,
            pix_fmt TEXT,
            disposition_json TEXT NOT NULL DEFAULT '{}',
            FOREIGN KEY (video_file_id) REFERENCES video_files(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS video_audit_findings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            video_file_id INTEGER NOT NULL,
            finding_type TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'warning',
            summary TEXT NOT NULL,
            details_json TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL,
            resolved_at TEXT,
            FOREIGN KEY (video_file_id) REFERENCES video_files(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS video_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            video_file_id INTEGER NOT NULL,
            job_type TEXT NOT NULL DEFAULT 'remux_audio',
            status TEXT NOT NULL DEFAULT 'queued',
            plan_json TEXT NOT NULL DEFAULT '{}',
            ffmpeg_cmd_json TEXT NOT NULL DEFAULT '[]',
            staging_temp_path TEXT,
            backup_orig_path TEXT,
            progress_pct REAL NOT NULL DEFAULT 0.0,
            speed TEXT,
            eta_seconds REAL,
            output_size_bytes INTEGER,
            error_message TEXT,
            created_at TEXT NOT NULL,
            started_at TEXT,
            completed_at TEXT,
            rolled_back_at TEXT,
            FOREIGN KEY (video_file_id) REFERENCES video_files(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS arr_webhook_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            event_type TEXT NOT NULL,
            payload_json TEXT NOT NULL DEFAULT '{}',
            video_file_id INTEGER,
            status TEXT NOT NULL DEFAULT 'received',
            error_message TEXT,
            received_at TEXT NOT NULL,
            processed_at TEXT,
            FOREIGN KEY (video_file_id) REFERENCES video_files(id) ON DELETE SET NULL
        );

        -- Shared Downstream Sync & Integration State
        CREATE TABLE IF NOT EXISTS sync_state (
            key TEXT PRIMARY KEY,
            jellyfin_last_refresh_at TEXT,
            radarr_reachable INTEGER NOT NULL DEFAULT 0,
            radarr_last_sync_at TEXT,
            sonarr_reachable INTEGER NOT NULL DEFAULT 0,
            sonarr_last_sync_at TEXT,
            control4_dirty INTEGER NOT NULL DEFAULT 0,
            control4_last_ack_at TEXT,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_music_folders_role ON music_folders(role);
        CREATE INDEX IF NOT EXISTS idx_music_folders_cluster ON music_folders(cluster_root_rel_path);
        CREATE INDEX IF NOT EXISTS idx_music_folders_parent ON music_folders(parent_rel_path);
        CREATE INDEX IF NOT EXISTS idx_music_tracks_folder ON music_tracks(folder_id);
        CREATE INDEX IF NOT EXISTS idx_music_tracks_cluster ON music_tracks(cluster_root_rel_path);
        CREATE INDEX IF NOT EXISTS idx_music_audit_findings_type ON music_audit_findings(finding_type, status);
        CREATE INDEX IF NOT EXISTS idx_music_rollback_items_batch ON music_rollback_items(batch_id);
        CREATE INDEX IF NOT EXISTS idx_video_files_library_status ON video_files(library_type, roku_status);
        CREATE INDEX IF NOT EXISTS idx_video_files_radarr ON video_files(radarr_movie_id);
        CREATE INDEX IF NOT EXISTS idx_video_files_sonarr ON video_files(sonarr_series_id);
        CREATE INDEX IF NOT EXISTS idx_video_streams_file ON video_streams(video_file_id);
        CREATE INDEX IF NOT EXISTS idx_video_audit_findings_file ON video_audit_findings(video_file_id);
        CREATE INDEX IF NOT EXISTS idx_video_jobs_status ON video_jobs(status);
        CREATE INDEX IF NOT EXISTS idx_arr_webhook_events_source ON arr_webhook_events(source, status);
        """
    )


def _add_column_if_missing(
    conn: sqlite3.Connection,
    table: str,
    column: str,
    definition: str,
) -> None:
    existing = {
        str(row["name"]).lower()
        for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    }
    if column.lower() not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _migration_003_mm_pass2_audit_and_disc_metadata(conn: sqlite3.Connection) -> None:
    _add_column_if_missing(
        conn, "music_folders", "appledouble_files_json", "TEXT NOT NULL DEFAULT '[]'"
    )
    _add_column_if_missing(conn, "music_tracks", "header_error", "TEXT")
    _add_column_if_missing(conn, "music_audit_findings", "fingerprint", "TEXT")
    _add_column_if_missing(conn, "music_audit_findings", "detector_code", "TEXT")
    _add_column_if_missing(
        conn, "music_audit_findings", "proposed_diff_json", "TEXT NOT NULL DEFAULT '{}'"
    )
    _add_column_if_missing(conn, "music_audit_findings", "dismissed_reason", "TEXT")
    _add_column_if_missing(conn, "music_audit_findings", "dismissed_at", "TEXT")

    conn.executescript(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_music_audit_findings_fingerprint
            ON music_audit_findings(fingerprint);
        CREATE INDEX IF NOT EXISTS idx_music_audit_findings_code_sev_status
            ON music_audit_findings(detector_code, severity, status);
        """
    )


def _migration_004_mm_pass3_rollback_and_sync(conn: sqlite3.Connection) -> None:
    _add_column_if_missing(conn, "music_rollback_batches", "description", "TEXT")
    _add_column_if_missing(conn, "music_rollback_batches", "job_id", "TEXT")
    _add_column_if_missing(conn, "music_rollback_batches", "created_at", "TEXT")
    _add_column_if_missing(
        conn, "music_rollback_batches", "processed_items", "INTEGER NOT NULL DEFAULT 0"
    )
    _add_column_if_missing(
        conn, "music_rollback_batches", "skipped_items", "INTEGER NOT NULL DEFAULT 0"
    )
    _add_column_if_missing(
        conn, "music_rollback_batches", "trigger_jellyfin_refresh", "INTEGER NOT NULL DEFAULT 1"
    )
    _add_column_if_missing(
        conn, "music_rollback_batches", "jellyfin_refresh_status", "TEXT"
    )
    _add_column_if_missing(
        conn, "music_rollback_batches", "finding_ids_json", "TEXT NOT NULL DEFAULT '[]'"
    )
    _add_column_if_missing(
        conn, "music_rollback_batches", "proposal_ids_json", "TEXT NOT NULL DEFAULT '[]'"
    )

    _add_column_if_missing(conn, "music_rollback_items", "finding_id", "INTEGER")
    _add_column_if_missing(conn, "music_rollback_items", "proposal_id", "INTEGER")
    _add_column_if_missing(
        conn, "music_rollback_items", "stripped_mb_ids_json", "TEXT NOT NULL DEFAULT '{}'"
    )
    _add_column_if_missing(
        conn, "music_rollback_items", "writer_status", "TEXT NOT NULL DEFAULT 'ok'"
    )
    _add_column_if_missing(
        conn, "music_rollback_items", "file_moved", "INTEGER NOT NULL DEFAULT 0"
    )

    _add_column_if_missing(
        conn, "sync_state", "control4_dirty_count", "INTEGER NOT NULL DEFAULT 0"
    )
    _add_column_if_missing(conn, "sync_state", "control4_last_dirty_at", "TEXT")
    _add_column_if_missing(conn, "sync_state", "jellyfin_scan_state", "TEXT")
    _add_column_if_missing(conn, "sync_state", "jellyfin_scan_progress_pct", "REAL")

    conn.executescript(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_music_rollback_batches_job_id
            ON music_rollback_batches(job_id);
        CREATE INDEX IF NOT EXISTS idx_music_rollback_batches_status
            ON music_rollback_batches(status);
        """
    )


def _migration_005_mm_pass4_video_inspector_and_arr(conn: sqlite3.Connection) -> None:
    # video_files Pass 4 extensions (keeping Migration 002 columns intact)
    _add_column_if_missing(conn, "video_files", "file_path", "TEXT")
    _add_column_if_missing(conn, "video_files", "title", "TEXT")
    _add_column_if_missing(conn, "video_files", "year", "INTEGER")
    _add_column_if_missing(conn, "video_files", "size_bytes", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "video_files", "mtime_ns", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "video_files", "overall_bitrate", "INTEGER")
    _add_column_if_missing(conn, "video_files", "is_foreign_film", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "video_files", "last_probed_at", "TEXT")
    _add_column_if_missing(conn, "video_files", "probe_error", "TEXT")
    _add_column_if_missing(conn, "video_files", "origin_reasons_json", "TEXT NOT NULL DEFAULT '[]'")
    _add_column_if_missing(conn, "video_files", "user_default_audio", "TEXT")

    # Backfill file_path / size_bytes from Migration 002 columns if any rows exist
    conn.execute(
        """
        UPDATE video_files
        SET file_path = COALESCE(file_path, path),
            size_bytes = CASE WHEN size_bytes = 0 AND file_size > 0 THEN file_size ELSE size_bytes END,
            last_probed_at = COALESCE(last_probed_at, inspected_at)
        WHERE file_path IS NULL OR size_bytes = 0 OR last_probed_at IS NULL
        """
    )

    # video_streams Pass 4 extensions
    _add_column_if_missing(conn, "video_streams", "codec_type", "TEXT")
    _add_column_if_missing(conn, "video_streams", "level", "INTEGER")
    _add_column_if_missing(conn, "video_streams", "color_transfer", "TEXT")
    _add_column_if_missing(conn, "video_streams", "color_primaries", "TEXT")
    _add_column_if_missing(conn, "video_streams", "is_commentary", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "video_streams", "side_data_json", "TEXT NOT NULL DEFAULT '[]'")
    conn.execute(
        """
        UPDATE video_streams
        SET codec_type = COALESCE(codec_type, stream_type)
        WHERE codec_type IS NULL
        """
    )

    # video_audit_findings Pass 4 extensions
    _add_column_if_missing(conn, "video_audit_findings", "code", "TEXT")
    _add_column_if_missing(conn, "video_audit_findings", "recommended_action", "TEXT")
    conn.execute(
        """
        UPDATE video_audit_findings
        SET code = COALESCE(code, finding_type)
        WHERE code IS NULL
        """
    )

    # arr_webhook_events Pass 4 extensions
    _add_column_if_missing(conn, "arr_webhook_events", "title", "TEXT")
    _add_column_if_missing(conn, "arr_webhook_events", "file_path", "TEXT")
    _add_column_if_missing(conn, "arr_webhook_events", "origin_lang", "TEXT")
    _add_column_if_missing(conn, "arr_webhook_events", "action_taken", "TEXT")

    conn.executescript(
        """
        CREATE INDEX IF NOT EXISTS idx_video_files_file_path ON video_files(file_path);
        CREATE INDEX IF NOT EXISTS idx_video_files_foreign ON video_files(is_foreign_film, roku_status);
        CREATE INDEX IF NOT EXISTS idx_video_files_tmdb ON video_files(tmdb_id);
        CREATE INDEX IF NOT EXISTS idx_video_files_tvdb ON video_files(tvdb_id);
        CREATE INDEX IF NOT EXISTS idx_video_audit_findings_code ON video_audit_findings(code, severity);
        CREATE INDEX IF NOT EXISTS idx_arr_webhook_events_received ON arr_webhook_events(received_at DESC);
        """
    )


def _migration_006_mm_pass5_video_worker(conn: sqlite3.Connection) -> None:
    # video_jobs Pass 5 worker telemetry, staging & rollback columns
    _add_column_if_missing(conn, "video_jobs", "stage", "TEXT NOT NULL DEFAULT 'queued'")
    _add_column_if_missing(conn, "video_jobs", "fps", "REAL")
    _add_column_if_missing(conn, "video_jobs", "total_size_bytes", "INTEGER")
    _add_column_if_missing(conn, "video_jobs", "source_path", "TEXT")
    _add_column_if_missing(conn, "video_jobs", "target_output_path", "TEXT")
    _add_column_if_missing(conn, "video_jobs", "backup_path", "TEXT")
    _add_column_if_missing(conn, "video_jobs", "backup_size_bytes", "INTEGER")
    _add_column_if_missing(conn, "video_jobs", "backup_deleted_at", "TEXT")
    _add_column_if_missing(conn, "video_jobs", "used_staging", "INTEGER NOT NULL DEFAULT 1")
    _add_column_if_missing(conn, "video_jobs", "allow_video_transcode", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "video_jobs", "hw_accel", "TEXT NOT NULL DEFAULT 'cpu'")
    _add_column_if_missing(conn, "video_jobs", "keep_lossless", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "video_jobs", "foreign_default_audio", "TEXT")
    _add_column_if_missing(conn, "video_jobs", "jellyfin_notified", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "video_jobs", "arr_notified", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "video_jobs", "notify_details_json", "TEXT NOT NULL DEFAULT '{}'")
    _add_column_if_missing(conn, "video_jobs", "updated_at", "TEXT")

    # Backfill backup_path from legacy backup_orig_path if present
    conn.execute(
        """
        UPDATE video_jobs
        SET backup_path = COALESCE(backup_path, backup_orig_path)
        WHERE backup_path IS NULL AND backup_orig_path IS NOT NULL
        """
    )

    # video_files Pass 5 post-swap webhook loop guard
    _add_column_if_missing(conn, "video_files", "last_swapped_mtime_ns", "INTEGER")
    _add_column_if_missing(conn, "video_files", "last_swapped_at", "TEXT")

    conn.executescript(
        """
        CREATE INDEX IF NOT EXISTS idx_video_jobs_file_status ON video_jobs(video_file_id, status);
        CREATE INDEX IF NOT EXISTS idx_video_jobs_created ON video_jobs(created_at DESC);
        """
    )


def _migration_007_mm_pass6_intake(conn: sqlite3.Connection) -> None:
    _add_column_if_missing(conn, "video_files", "source", "TEXT NOT NULL DEFAULT 'library'")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS intake_items (
            intake_id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'intake',
            filename TEXT NOT NULL,
            source_path TEXT NOT NULL,
            output_path TEXT,
            size_bytes INTEGER NOT NULL DEFAULT 0,
            extension TEXT NOT NULL DEFAULT '',
            format_detected TEXT,
            video_file_id INTEGER,
            status TEXT NOT NULL DEFAULT 'inspected',
            tags_json TEXT NOT NULL DEFAULT '{}',
            anomalies_json TEXT NOT NULL DEFAULT '[]',
            committed_library TEXT,
            committed_path TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_intake_items_created ON intake_items(created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_video_files_source ON video_files(source);
        """
    )


MIGRATIONS: tuple[tuple[int, str, object], ...] = (
    (1, "legacy_music_tables", _migration_001_legacy_music_tables),
    (2, "media_medic_unified_schema", _migration_002_media_medic_unified_schema),
    (3, "mm_pass2_audit_and_disc_metadata", _migration_003_mm_pass2_audit_and_disc_metadata),
    (4, "mm_pass3_rollback_and_sync", _migration_004_mm_pass3_rollback_and_sync),
    (5, "mm_pass4_video_inspector_and_arr", _migration_005_mm_pass4_video_inspector_and_arr),
    (6, "mm_pass5_video_worker", _migration_006_mm_pass5_video_worker),
    (7, "mm_pass6_intake", _migration_007_mm_pass6_intake),
)


def init_db(db_path: Path | None = None) -> str:
    """Initialize SQLite WAL database and run idempotent versioned schema migrations."""
    conn = connect_db(db_path, autocommit_mode=True)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )
        applied_rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
        applied_versions = {int(r["version"]) for r in applied_rows}

        for version, name, migrate_fn in MIGRATIONS:
            if version in applied_versions:
                continue
            migrate_fn(conn)
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                    (version, name, _utc_now_iso()),
                )
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

        # Ensure default sync_state row exists
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                """
                INSERT OR IGNORE INTO sync_state (
                    key, control4_dirty, updated_at
                ) VALUES ('global', 0, ?)
                """,
                (_utc_now_iso(),),
            )
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

        row = conn.execute("PRAGMA journal_mode;").fetchone()
        return str(row[0]).lower() if row else "wal"
    finally:
        conn.close()
