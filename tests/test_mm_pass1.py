from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.cohesion import (
    evaluate_cluster_cohesion,
    resolve_cluster_album_artist,
    validate_atomic_cluster_proposal,
)
from backend.config import get_settings
from backend.db import chunk_ids, connect_db, init_db
from backend.folder_classifier import (
    FolderRole,
    classify_music_tree,
    is_appledouble_or_junk,
)
from backend.folder_parser import parse_folder_metadata

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestMmPass1Foundation(unittest.TestCase):
    def test_folder_role_taxonomy_and_appledouble_exclusion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "music"
            # Artist -> Album
            album = root / "Beck" / "2005-03-29 - Guero (DVD-A 5.1)"
            album.mkdir(parents=True)
            (album / "01 - E-Pro.flac").write_bytes(b"fake")
            (album / "._01 - E-Pro.flac").write_bytes(b"appledouble")
            (album / ".DS_Store").write_bytes(b"junk")

            # Box Set with Disc 1 & Disc 2
            box = root / "Bill Evans - Complete Riverside Recordings"
            (box / "Disc 1").mkdir(parents=True)
            (box / "Disc 2").mkdir(parents=True)
            (box / "Disc 1" / "01 - Track.flac").write_bytes(b"fake")
            (box / "Disc 2" / "01 - Track.flac").write_bytes(b"fake")

            # Dump / Singles container (by content: >= 5 loose files across >= 4 distinct artists)
            dump = root / "Misc Crate"
            dump.mkdir(parents=True)
            for fname in [
                "Artist One - Track A.mp3",
                "Artist Two - Track B.mp3",
                "Artist Three - Track C.mp3",
                "Artist Four - Track D.mp3",
                "Artist Five - Track E.mp3",
            ]:
                (dump / fname).write_bytes(b"fake")

            # Named dump container
            named_dump = root / "OG Files"
            named_dump.mkdir(parents=True)
            (named_dump / "rough.mp3").write_bytes(b"fake")

            classified = {f.rel_path: f for f in classify_music_tree(root)}

            self.assertEqual(classified["."].role, FolderRole.ROOT_CONTAINER)
            self.assertEqual(classified["Beck"].role, FolderRole.ARTIST_CONTAINER)
            self.assertEqual(
                classified["Beck/2005-03-29 - Guero (DVD-A 5.1)"].role,
                FolderRole.ALBUM_ROOT,
            )
            self.assertEqual(
                len(classified["Beck/2005-03-29 - Guero (DVD-A 5.1)"].direct_audio_files),
                1,
            )
            self.assertEqual(
                len(classified["Beck/2005-03-29 - Guero (DVD-A 5.1)"].appledouble_files),
                2,
            )

            # Box set unified single cluster
            box_node = classified["Bill Evans - Complete Riverside Recordings"]
            self.assertEqual(box_node.role, FolderRole.BOX_SET_ROOT)
            self.assertEqual(box_node.disc_count, 2)
            self.assertEqual(box_node.total_track_count, 2)
            self.assertEqual(
                classified["Bill Evans - Complete Riverside Recordings/Disc 1"].role,
                FolderRole.DISC_SUBFOLDER,
            )
            self.assertEqual(
                classified["Bill Evans - Complete Riverside Recordings/Disc 1"].cluster_root_rel_path,
                "Bill Evans - Complete Riverside Recordings",
            )
            self.assertEqual(
                classified["Bill Evans - Complete Riverside Recordings/Disc 2"].cluster_root_rel_path,
                "Bill Evans - Complete Riverside Recordings",
            )

            self.assertEqual(
                classified["Misc Crate"].role,
                FolderRole.DUMP_OR_SINGLES_CONTAINER,
            )
            self.assertEqual(
                classified["OG Files"].role,
                FolderRole.DUMP_OR_SINGLES_CONTAINER,
            )

            self.assertTrue(is_appledouble_or_junk("._01 - Track.mp3"))
            self.assertTrue(is_appledouble_or_junk(".DS_Store"))
            self.assertTrue(is_appledouble_or_junk("Thumbs.db"))
            self.assertFalse(is_appledouble_or_junk("01 - Track.flac"))

    def test_atomic_album_cohesion_rejects_partial_or_split_proposals(self) -> None:
        cluster_paths = [
            "/media/music/Box/Disc 1/01.flac",
            "/media/music/Box/Disc 1/02.flac",
            "/media/music/Box/Disc 2/01.flac",
            "/media/music/Box/Disc 2/._01.flac",  # AppleDouble ignored
        ]

        # Reject partial-album proposal (missing Disc 2/01.flac)
        partial = validate_atomic_cluster_proposal(
            "Box",
            FolderRole.BOX_SET_ROOT,
            cluster_paths,
            [
                {"path": "/media/music/Box/Disc 1/01.flac", "album": "Complete", "album_artist": "Bill Evans"},
                {"path": "/media/music/Box/Disc 1/02.flac", "album": "Complete", "album_artist": "Bill Evans"},
            ],
        )
        self.assertFalse(partial.valid)
        self.assertTrue(any("Partial-album proposal rejected" in e for e in partial.errors))

        # Reject split album titles inside cluster
        split_titles = validate_atomic_cluster_proposal(
            "Box",
            FolderRole.BOX_SET_ROOT,
            cluster_paths,
            [
                {"path": "/media/music/Box/Disc 1/01.flac", "album": "Complete (Disc 1)", "album_artist": "Bill Evans"},
                {"path": "/media/music/Box/Disc 1/02.flac", "album": "Complete (Disc 1)", "album_artist": "Bill Evans"},
                {"path": "/media/music/Box/Disc 2/01.flac", "album": "Complete (Disc 2)", "album_artist": "Bill Evans"},
            ],
        )
        self.assertFalse(split_titles.valid)

        # Accept 100% consistent atomic proposal
        valid = validate_atomic_cluster_proposal(
            "Box",
            FolderRole.BOX_SET_ROOT,
            cluster_paths,
            [
                {"path": "/media/music/Box/Disc 1/01.flac", "album": "Complete Riverside Recordings", "album_artist": "Bill Evans"},
                {"path": "/media/music/Box/Disc 1/02.flac", "album": "Complete Riverside Recordings", "album_artist": "Bill Evans"},
                {"path": "/media/music/Box/Disc 2/01.flac", "album": "Complete Riverside Recordings", "album_artist": "Bill Evans"},
            ],
        )
        self.assertTrue(valid.valid)
        self.assertEqual(valid.expected_track_count, 3)

        # Attribution rule checks
        self.assertEqual(resolve_cluster_album_artist(["Sole Artist", "Sole Artist"]), "Sole Artist")
        self.assertEqual(resolve_cluster_album_artist(["Artist A", "Artist B"]), "Various Artists")

        report = evaluate_cluster_cohesion(
            "Album",
            FolderRole.ALBUM_ROOT,
            [
                {"path": "/a/01.flac", "album": "Album", "album_artist": "Artist"},
                {"path": "/a/._01.flac", "album": "Junk", "album_artist": "Junk"},
            ],
        )
        self.assertEqual(report.status, "cohesive")
        self.assertEqual(report.track_count, 1)
        self.assertEqual(report.appledouble_ignored_count, 1)

    def test_sqlite_wal_migrations_chunking_and_legacy_db_migration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            legacy_db = data_dir / "music_curator.db"
            conn_old = sqlite3.connect(str(legacy_db))
            conn_old.execute("CREATE TABLE legacy_marker (id INTEGER PRIMARY KEY, note TEXT)")
            conn_old.execute("INSERT INTO legacy_marker (note) VALUES ('preserved')")
            conn_old.commit()
            conn_old.close()

            target_db = data_dir / "media_medic.db"
            mode = init_db(target_db)
            self.assertEqual(mode, "wal")
            self.assertTrue(target_db.exists())

            conn = connect_db(target_db)
            try:
                self.assertEqual(conn.execute("PRAGMA busy_timeout;").fetchone()[0], 15000)
                self.assertEqual(conn.execute("PRAGMA foreign_keys;").fetchone()[0], 1)

                # Legacy data preserved via auto-migration
                marker = conn.execute("SELECT note FROM legacy_marker").fetchone()[0]
                self.assertEqual(marker, "preserved")

                # Verify all Pass 1-5 tables exist
                tables = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    ).fetchall()
                }
                for required in (
                    "schema_migrations",
                    "music_folders",
                    "music_tracks",
                    "music_audit_findings",
                    "music_rollback_batches",
                    "music_rollback_items",
                    "video_files",
                    "video_streams",
                    "video_audit_findings",
                    "video_jobs",
                    "arr_webhook_events",
                    "sync_state",
                ):
                    self.assertIn(required, tables)

                # Verify Radarr/Sonarr columns on video_files
                vf_cols = {
                    row[1]
                    for row in conn.execute("PRAGMA table_info(video_files)").fetchall()
                }
                for col in (
                    "radarr_movie_id",
                    "sonarr_series_id",
                    "sonarr_episode_file_id",
                    "tmdb_id",
                    "tvdb_id",
                    "arr_original_language",
                    "arr_original_title",
                    "arr_synced_at",
                ):
                    self.assertIn(col, vf_cols)
            finally:
                conn.close()

        # Verify 400-ID chunking
        chunks = list(chunk_ids(list(range(950))))
        self.assertEqual([len(c) for c in chunks], [400, 400, 150])

    def test_config_defaults_and_docker_artifacts(self) -> None:
        settings = get_settings()
        self.assertEqual(settings.app_name, "Media Medic")
        self.assertEqual(settings.app_short, "MM")
        self.assertFalse(settings.relocate_files_default)
        self.assertFalse(settings.external_enrichment_default)
        self.assertFalse(settings.arr_auto_remux_on_import)
        self.assertEqual(settings.min_free_space_multiplier, 1.15)
        self.assertEqual(settings.jellyfin_music_lib_id, "7e64e319657a9516ec78490da03edccb")

        dockerfile = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("ffmpeg", dockerfile)
        self.assertIn("Media Medic", dockerfile)
        self.assertNotIn("Music Metadata Medic", dockerfile)

        compose = (PROJECT_ROOT / "docker-compose.snippet.yml").read_text(encoding="utf-8")
        self.assertIn("media-medic:", compose)
        self.assertIn("media_medic_data:/data", compose)
        self.assertIn("D:/Jellymedia/Music:/media/music:rw", compose)
        self.assertIn("D:/Jellymedia/Movies:/media/movies:rw", compose)
        self.assertIn("D:/Jellymedia/TV:/media/tv:rw", compose)
        self.assertIn("C:/Temp/media-medic:/staging:rw", compose)
        self.assertNotIn("D:\\", compose)
        self.assertIn('"3090:3090"', compose)

    def test_system_info_reports_free_space_and_integrations(self) -> None:
        from backend.system_info import build_system_info

        with tempfile.TemporaryDirectory() as tmp:
            music_dir = Path(tmp) / "music"
            staging_dir = Path(tmp) / "staging"
            music_dir.mkdir()
            staging_dir.mkdir()

            old_env = {
                k: os.environ.get(k)
                for k in ("MUSIC_ROOT", "STAGING_ROOT", "RADARR_API_KEY", "SONARR_API_KEY")
            }
            try:
                os.environ["MUSIC_ROOT"] = str(music_dir)
                os.environ["STAGING_ROOT"] = str(staging_dir)
                os.environ["RADARR_API_KEY"] = ""
                os.environ["SONARR_API_KEY"] = ""

                info = build_system_info(probe_timeout=0.5)
                self.assertEqual(info["app_name"], "Media Medic")
                self.assertEqual(info["short_name"], "MM")
                self.assertIsInstance(info["free_space_gb"]["music"], float)
                self.assertIsInstance(info["free_space_gb"]["staging"], float)
                self.assertIn("jellyfin", info["integrations"])
                self.assertIn("radarr", info["integrations"])
                self.assertIn("sonarr", info["integrations"])
                self.assertEqual(info["integrations"]["radarr"]["status"], "unconfigured")
                self.assertEqual(info["integrations"]["sonarr"]["status"], "unconfigured")
            finally:
                for k, v in old_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
