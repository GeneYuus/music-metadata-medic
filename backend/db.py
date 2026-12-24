from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

DEFAULT_DB_PATH = "/data/music_curator.db"


def get_db_path() -> Path:
    raw = os.environ.get("MUSIC_CURATOR_DB_PATH", DEFAULT_DB_PATH)
    return Path(raw)


def ensure_db_parent(db_path: Path) -> None:
    if str(db_path) != ":memory:":
        db_path.parent.mkdir(parents=True, exist_ok=True)


def connect_db(db_path: Path | None = None) -> sqlite3.Connection:
    target = db_path or get_db_path()
    ensure_db_parent(target)
    conn = sqlite3.connect(str(target), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


@contextmanager
def db_session(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    conn = connect_db(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path | None = None) -> str:
    with db_session(db_path) as conn:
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
                relocate_files INTEGER NOT NULL DEFAULT 1,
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
        row = conn.execute("PRAGMA journal_mode;").fetchone()
        return str(row[0]).lower() if row else "wal"

