from __future__ import annotations

import json
import os
import struct
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from backend.db import db_session, db_write_session, init_db
from backend.music_writer import (
    _assemble_flac_bytes,
    _encode_vorbis_comment_block,
    _parse_id3_frames_stdlib,
    _parse_vorbis_comment_block,
    _split_flac_blocks,
    _split_mp3_id3_header,
    detect_magic_container,
    read_audio_tags_snapshot,
    write_audio_tags,
)
from backend.rollback import (
    get_music_rollback_batch,
    list_music_rollback_batches,
    rollback_music_batch,
    start_music_apply_job,
)
from backend.sync import (
    build_sync_status_payload,
    mark_control4_scanned,
    poll_jellyfin_scan_status,
    trigger_jellyfin_refresh,
)

try:
    from fastapi.testclient import TestClient
    from backend.main import app as fastapi_app
except Exception:  # pragma: no cover - optional in stdlib-only runtime
    TestClient = None  # type: ignore[assignment]
    fastapi_app = None  # type: ignore[assignment]


def _build_minimal_mp3_payload() -> bytes:
    frame = bytes([0xFF, 0xFB, 0x90, 0x00]) + (b"\x00" * 413)
    return frame * 4


def _encode_synchsafe(size: int) -> bytes:
    return bytes(
        [
            (size >> 21) & 0x7F,
            (size >> 14) & 0x7F,
            (size >> 7) & 0x7F,
            size & 0x7F,
        ]
    )


def _make_id3v24_mp3(
    path: Path,
    *,
    artist: str,
    album_artist: str,
    album: str,
    title: str,
    track_no: int = 1,
    disc_no: int = 1,
    year: int = 1998,
    mb_album_id: str | None = None,
    mb_aa_id: str | None = None,
) -> bytes:
    """Create a real binary MP3 with ID3v2.4 frames + optional MusicBrainz TXXX frames."""
    frames: list[bytes] = []

    def _add_text(fid: str, val: str) -> None:
        body = b"\x03" + val.encode("utf-8")
        frames.append(fid.encode("ascii") + _encode_synchsafe(len(body)) + b"\x00\x00" + body)

    def _add_txxx(desc: str, val: str) -> None:
        body = b"\x03" + desc.encode("utf-8") + b"\x00" + val.encode("utf-8")
        frames.append(b"TXXX" + _encode_synchsafe(len(body)) + b"\x00\x00" + body)

    _add_text("TPE1", artist)
    _add_text("TPE2", album_artist)
    _add_text("TALB", album)
    _add_text("TIT2", title)
    _add_text("TRCK", str(track_no))
    _add_text("TPOS", str(disc_no))
    _add_text("TDRC", str(year))
    if mb_album_id:
        _add_txxx("MusicBrainz Album Id", mb_album_id)
    if mb_aa_id:
        _add_txxx("MusicBrainz Album Artist Id", mb_aa_id)

    body_all = b"".join(frames)
    header = b"ID3" + bytes([4, 0, 0]) + _encode_synchsafe(len(body_all)) + body_all
    data = header + _build_minimal_mp3_payload()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def _make_flac_file(
    path: Path,
    *,
    artist: str,
    album_artist: str,
    album: str,
    title: str,
    track_no: int = 1,
    disc_no: int = 1,
    year: int = 2001,
    mb_album_id: str | None = None,
    mb_release_group_id: str | None = None,
    mb_aa_id: str | None = None,
) -> bytes:
    """Create a real binary FLAC file with STREAMINFO + VorbisComment metadata block."""
    streaminfo = bytearray(34)
    struct.pack_into(">HH", streaminfo, 0, 4096, 4096)
    packed_audio = (44100 << 44) | (1 << 41) | (15 << 36) | 0
    streaminfo[10:18] = packed_audio.to_bytes(8, "big")

    comments: list[tuple[str, str]] = [
        ("artist", artist),
        ("albumartist", album_artist),
        ("album", album),
        ("title", title),
        ("tracknumber", str(track_no)),
        ("discnumber", str(disc_no)),
        ("date", str(year)),
    ]
    if mb_album_id:
        comments.append(("MUSICBRAINZ_ALBUMID", mb_album_id))
    if mb_release_group_id:
        comments.append(("MUSICBRAINZ_RELEASEGROUPID", mb_release_group_id))
    if mb_aa_id:
        comments.append(("MUSICBRAINZ_ALBUMARTISTID", mb_aa_id))

    vc_block = _encode_vorbis_comment_block("reference libFLAC", comments)
    data = _assemble_flac_bytes([(0, bytes(streaminfo)), (4, vc_block)], b"\xff\xf8\x69\x04\x00\x00")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def _make_m4a_as_mp3(path: Path) -> bytes:
    """Create a misnamed .mp3 file that actually carries an ISO BMFF M4A/MP4 `ftyp` header."""
    data = b"\x00\x00\x00\x18ftypM4A \x00\x00\x00\x00M4A mp42isom" + (b"\x00" * 64)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


class _MockJellyfinServer:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.scan_state = "Running"
        self.scan_progress = 42.5
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> str:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                outer.requests.append(
                    {
                        "method": "GET",
                        "path": parsed.path,
                        "query": parse_qs(parsed.query),
                        "auth": self.headers.get("Authorization"),
                    }
                )
                if parsed.path == "/ScheduledTasks":
                    payload = json.dumps(
                        [
                            {
                                "Name": "Scan Media Library",
                                "Key": "RefreshLibrary",
                                "State": outer.scan_state,
                                "CurrentProgressPercentage": outer.scan_progress,
                                "LastExecutionResult": {
                                    "EndTimeUtc": "2026-12-25T05:00:00Z"
                                },
                            }
                        ]
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return

                if parsed.path == "/Library/VirtualFolders":
                    payload = json.dumps(
                        [
                            {"Name": "Music", "CollectionType": "music", "ItemId": "7e64e319657a9516ec78490da03edccb"},
                            {"Name": "Movies", "CollectionType": "movies", "ItemId": "movies-lib-01"},
                            {"Name": "TV Shows", "CollectionType": "tvshows", "ItemId": "tv-lib-02"},
                        ]
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return

                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                outer.requests.append(
                    {
                        "method": "POST",
                        "path": parsed.path,
                        "query": parse_qs(parsed.query),
                        "auth": self.headers.get("Authorization"),
                    }
                )
                if parsed.path.endswith("/Refresh"):
                    self.send_response(204)
                    self.end_headers()
                    return
                self.send_response(404)
                self.end_headers()

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        host, port = self._server.server_address
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return f"http://{host}:{port}"

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()


class TestMmPass3WriterRollbackAndSync(unittest.TestCase):
    def test_write_audio_tags_str_and_path_id3v23_mbid_strip_and_appledouble(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mp3_str_file = root / "01 - Track One.mp3"
            mp3_path_file = root / "02 - Track Two.mp3"
            appledouble = root / "._01 - Track One.mp3"

            _make_id3v24_mp3(
                mp3_str_file,
                artist="J Majik",
                album_artist="Odyssey",
                album="Split CD",
                title="Track One",
                track_no=1,
                mb_album_id="mb-stale-alb-111",
                mb_aa_id="mb-stale-aa-222",
            )
            _make_id3v24_mp3(
                mp3_path_file,
                artist="J Majik",
                album_artist="Odyssey",
                album="Split CD",
                title="Track Two",
                track_no=2,
                mb_album_id="mb-stale-alb-333",
                mb_aa_id="mb-stale-aa-444",
            )
            ad_bytes = b"\x00\x05\x16\x07APPLEDOUBLE_HEADER"
            appledouble.write_bytes(ad_bytes)

            # 1. Accepts str input, writes ID3v2.3, strips stale MusicBrainz IDs
            res_str = write_audio_tags(
                str(mp3_str_file),
                {"album_artist": "J Majik", "album": "Slow Motion", "year": 1998},
                strip_mb_ids=True,
            )
            self.assertEqual(res_str.status, "ok")
            self.assertEqual(res_str.id3_version, "2.3")
            self.assertTrue(len(res_str.stripped_mb_ids) >= 2)

            raw_after = mp3_str_file.read_bytes()
            self.assertTrue(raw_after.startswith(b"ID3\x03\x00"), "MP3 must be saved as ID3v2.3")
            hdr, _, ver = _split_mp3_id3_header(raw_after)
            self.assertEqual(ver, "2.3")
            frames = _parse_id3_frames_stdlib(hdr)
            self.assertEqual(frames.get("TPE2"), ["J Majik"])
            self.assertEqual(frames.get("TALB"), ["Slow Motion"])
            self.assertEqual(frames.get("TYER"), ["1998"])
            # MusicBrainz IDs must be completely stripped
            self.assertFalse(any("musicbrainz" in k.lower() for k in frames.keys()))

            # 2. Accepts Path input
            res_path = write_audio_tags(
                mp3_path_file,
                {"album_artist": "J Majik", "album": "Slow Motion"},
                strip_mb_ids=True,
            )
            self.assertEqual(res_path.status, "ok")
            self.assertTrue(mp3_path_file.read_bytes().startswith(b"ID3\x03\x00"))
            snap2 = read_audio_tags_snapshot(mp3_path_file)
            self.assertEqual(snap2["album_artist"], "J Majik")
            self.assertEqual(snap2["mb_ids"], {})

            # 3. Rejects ._* AppleDouble cleanly without touching bytes
            res_ad = write_audio_tags(str(appledouble), {"album": "Should Skip"})
            self.assertEqual(res_ad.status, "skipped_appledouble")
            self.assertEqual(appledouble.read_bytes(), ad_bytes)

    def test_flac_uppercase_vorbis_keys_and_mbid_stripping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            flac_path = Path(tmp) / "01 - Come Together.flac"
            _make_flac_file(
                flac_path,
                artist="The Beatles",
                album_artist="Wrong Label Artist",
                album="Wrong Split Album",
                title="Come Together",
                track_no=1,
                disc_no=1,
                year=1969,
                mb_album_id="mb-alb-999",
                mb_release_group_id="mb-rg-888",
                mb_aa_id="mb-aa-777",
            )

            res = write_audio_tags(
                flac_path,
                {
                    "artist": "The Beatles",
                    "album_artist": "The Beatles",
                    "album": "Abbey Road",
                    "track_no": 1,
                    "disc_no": 1,
                    "year": 1969,
                },
                strip_mb_ids=True,
            )
            self.assertEqual(res.status, "ok")
            self.assertEqual(len(res.stripped_mb_ids), 3)

            blocks, _ = _split_flac_blocks(flac_path.read_bytes())
            vc_blocks = [bdata for btype, bdata in blocks if btype == 4]
            self.assertEqual(len(vc_blocks), 1)
            _, comments = _parse_vorbis_comment_block(vc_blocks[0])
            keys_seen = {k for k, _ in comments}
            for canonical_upper in ("ARTIST", "ALBUMARTIST", "ALBUM", "TRACKNUMBER", "DISCNUMBER", "DATE"):
                self.assertIn(canonical_upper, keys_seen)
            self.assertFalse(any("musicbrainz" in k.lower() for k in keys_seen))

    def test_format_header_mismatch_guard_skips_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            m4a_as_mp3 = Path(tmp) / "01 - Disguised.mp3"
            orig_bytes = _make_m4a_as_mp3(m4a_as_mp3)

            self.assertEqual(detect_magic_container(m4a_as_mp3), "m4a")
            res = write_audio_tags(m4a_as_mp3, {"album_artist": "Safe Artist", "album": "Safe Album"})
            self.assertEqual(res.status, "skipped_format_mismatch")
            self.assertEqual(res.warning_code, "FORMAT_MISMATCH")
            self.assertEqual(res.format_detected, "m4a")
            self.assertEqual(m4a_as_mp3.read_bytes(), orig_bytes, "Misnamed file must never be mutated")

    def test_three_track_batch_apply_and_byte_for_byte_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "music"
            db_path = Path(tmp) / "data" / "media_medic.db"
            init_db(db_path)

            album_dir = root / "Miles Davis" / "Kind of Blue (1959)"
            t1 = album_dir / "01 - So What.flac"
            t2 = album_dir / "02 - Freddie Freeloader.flac"
            t3 = album_dir / "03 - Blue in Green.mp3"
            ad = album_dir / "._01 - So What.flac"
            mismatch = album_dir / "04 - M4A_As_MP3.mp3"

            orig_t1 = _make_flac_file(
                t1,
                artist="Miles Davis",
                album_artist="Odyssey",
                album="Wrong Split",
                title="So What",
                track_no=1,
                disc_no=1,
                year=1959,
                mb_album_id="mb-t1-alb",
                mb_aa_id="mb-t1-aa",
            )
            orig_t2 = _make_flac_file(
                t2,
                artist="Miles Davis",
                album_artist="Odyssey",
                album="Wrong Split",
                title="Freddie Freeloader",
                track_no=2,
                disc_no=1,
                year=1959,
                mb_album_id="mb-t2-alb",
                mb_aa_id="mb-t2-aa",
            )
            orig_t3 = _make_id3v24_mp3(
                t3,
                artist="Miles Davis",
                album_artist="Odyssey",
                album="Wrong Split",
                title="Blue in Green",
                track_no=3,
                disc_no=1,
                year=1959,
                mb_album_id="mb-t3-alb",
                mb_aa_id="mb-t3-aa",
            )
            ad.write_bytes(b"APPLEDOUBLE")
            orig_mismatch = _make_m4a_as_mp3(mismatch)

            # Seed music_folders & music_tracks to verify immediate SQLite sync without re-walk
            with db_write_session(db_path) as wconn:
                cur = wconn.execute(
                    """
                    INSERT INTO music_folders (
                        rel_path, abs_path, folder_name, role, cluster_root_rel_path, scanned_at
                    ) VALUES ('Miles Davis/Kind of Blue (1959)', ?, 'Kind of Blue (1959)',
                              'ALBUM_ROOT', 'Miles Davis/Kind of Blue (1959)', '2026-01-01T00:00:00Z')
                    """,
                    (album_dir.as_posix(),),
                )
                fid = int(cur.lastrowid)
                for p, title, tno, fmt in (
                    (t1, "So What", 1, "flac"),
                    (t2, "Freddie Freeloader", 2, "flac"),
                    (t3, "Blue in Green", 3, "mp3"),
                ):
                    wconn.execute(
                        """
                        INSERT INTO music_tracks (
                            folder_id, cluster_root_rel_path, path, rel_path, filename, format,
                            artist, album_artist, album, title, track_no, disc_no, year,
                            mtime, file_size, scanned_at
                        ) VALUES (?, 'Miles Davis/Kind of Blue (1959)', ?, ?, ?, ?,
                                  'Miles Davis', 'Odyssey', 'Wrong Split', ?, ?, 1, 1959,
                                  1.0, 100, '2026-01-01T00:00:00Z')
                        """,
                        (fid, p.resolve().as_posix(), p.name, p.name, fmt, title, tno),
                    )

            # Apply 3 valid tracks + 1 AppleDouble + 1 FORMAT_MISMATCH (testing per-file fault isolation)
            applied = start_music_apply_job(
                db_path=db_path,
                music_root=root,
                description="Fix Kind of Blue album_artist",
                items=[
                    {"path": str(t1), "tags": {"album_artist": "Miles Davis", "album": "Kind of Blue"}},
                    {"path": str(t2), "tags": {"album_artist": "Miles Davis", "album": "Kind of Blue"}},
                    {"path": str(t3), "tags": {"album_artist": "Miles Davis", "album": "Kind of Blue"}},
                    {"path": str(ad), "tags": {"album_artist": "Miles Davis"}},
                    {"path": str(mismatch), "tags": {"album_artist": "Miles Davis"}},
                ],
                relocate_files=False,
                strip_mb_ids=True,
                trigger_jellyfin_refresh_flag=False,
                wait=True,
            )

            batch_id = applied["batch_id"]
            self.assertEqual(applied["status"], "completed")
            self.assertEqual(applied["total_items"], 5)
            self.assertEqual(applied["succeeded_items"], 3)
            self.assertEqual(applied["skipped_items"], 2)
            self.assertEqual(applied["failed_items"], 0)
            self.assertTrue(applied["job_id"].startswith("mm-music-"))

            # Verify tags mutated on disk & MBIDs stripped
            for fpath in (t1, t2, t3):
                snap = read_audio_tags_snapshot(fpath)
                self.assertEqual(snap["album_artist"], "Miles Davis")
                self.assertEqual(snap["album"], "Kind of Blue")
                self.assertEqual(snap["mb_ids"], {})
            self.assertTrue(t3.read_bytes().startswith(b"ID3\x03\x00"))
            self.assertEqual(mismatch.read_bytes(), orig_mismatch)

            # Verify SQLite music_tracks updated immediately without re-walk
            with db_session(db_path) as conn:
                rows = conn.execute(
                    "SELECT album_artist, album FROM music_tracks ORDER BY track_no ASC"
                ).fetchall()
                self.assertEqual(len(rows), 3)
                for row in rows:
                    self.assertEqual(row["album_artist"], "Miles Davis")
                    self.assertEqual(row["album"], "Kind of Blue")

                # Control4 dirty count incremented by 3
                sync_state = build_sync_status_payload(conn, poll_jellyfin=False)
                self.assertTrue(sync_state["control4_dirty"])
                self.assertEqual(sync_state["control4_dirty_count"], 3)
                self.assertIsNotNone(sync_state["control4_last_dirty_at"])

            # Verify list endpoint data
            listing = list_music_rollback_batches(db_path=db_path)
            self.assertEqual(listing["total"], 1)
            self.assertEqual(listing["items"][0]["batch_id"], batch_id)

            # Atomic Rollback -> MUST restore all 3 tracks byte-for-byte including stripped MBIDs!
            rb = rollback_music_batch(batch_id, db_path=db_path, music_root=root)
            self.assertIsNotNone(rb)
            assert rb is not None
            self.assertEqual(rb["batch"]["status"], "rolled_back")
            self.assertEqual(rb["restored_items"], 3)
            self.assertEqual(rb["failed_restorations"], 0)

            self.assertEqual(t1.read_bytes(), orig_t1, "FLAC track 1 must restore byte-for-byte")
            self.assertEqual(t2.read_bytes(), orig_t2, "FLAC track 2 must restore byte-for-byte")
            self.assertEqual(t3.read_bytes(), orig_t3, "MP3 track 3 must restore byte-for-byte (including ID3v2.4 & MBIDs)")

            # Verify stripped MusicBrainz IDs are back in restored snapshots
            self.assertEqual(read_audio_tags_snapshot(t1)["mb_ids"].get("MUSICBRAINZ_ALBUMID"), ["mb-t1-alb"])
            self.assertEqual(read_audio_tags_snapshot(t3)["mb_ids"].get("TXXX:MusicBrainz Album Id"), ["mb-t3-alb"])

            # Verify SQLite music_tracks reverted cleanly
            with db_session(db_path) as conn:
                rows = conn.execute(
                    "SELECT album_artist, album FROM music_tracks ORDER BY track_no ASC"
                ).fetchall()
                for row in rows:
                    self.assertEqual(row["album_artist"], "Odyssey")
                    self.assertEqual(row["album"], "Wrong Split")

            # Duplicate rollback must be rejected
            with self.assertRaises(ValueError):
                rollback_music_batch(batch_id, db_path=db_path, music_root=root)

    def test_background_job_polling_and_path_confinement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "music"
            db_path = Path(tmp) / "data" / "media_medic.db"
            init_db(db_path)

            t1 = root / "Artist" / "Album" / "01 - Track.flac"
            _make_flac_file(t1, artist="Artist", album_artist="Old", album="Old", title="Track")

            # Path traversal outside music_root must be blocked
            with self.assertRaises(PermissionError):
                start_music_apply_job(
                    db_path=db_path,
                    music_root=root,
                    items=[{"path": str(root / ".." / "outside.flac"), "tags": {"album": "Evil"}}],
                    wait=True,
                )

            # Async background apply + live job polling
            job = start_music_apply_job(
                db_path=db_path,
                music_root=root,
                items=[{"path": str(t1), "tags": {"album_artist": "Artist", "album": "Album"}}],
                trigger_jellyfin_refresh_flag=False,
                wait=False,
            )
            job_id = job["job_id"]
            self.assertIsNotNone(job_id)

            deadline = time.time() + 5.0
            final_job = None
            while time.time() < deadline:
                polled = get_music_rollback_batch(db_path=db_path, job_id=job_id)
                assert polled is not None
                if polled["status"] in {"completed", "completed_with_errors", "failed"}:
                    final_job = polled
                    break
                time.sleep(0.05)

            self.assertIsNotNone(final_job)
            assert final_job is not None
            self.assertEqual(final_job["status"], "completed")
            self.assertEqual(final_job["progress_pct"], 100.0)
            self.assertEqual(final_job["succeeded_items"], 1)

    def test_jellyfin_fullrefresh_scheduled_tasks_polling_and_control4_ack(self) -> None:
        mock_jf = _MockJellyfinServer()
        base_url = mock_jf.start()
        prev_env = {
            k: os.environ.get(k)
            for k in ("JELLYFIN_URL", "JELLYFIN_API_KEY", "JELLYFIN_MUSIC_LIB_ID")
        }
        try:
            os.environ["JELLYFIN_URL"] = base_url
            os.environ["JELLYFIN_API_KEY"] = "test-jf-secret-key"
            os.environ["JELLYFIN_MUSIC_LIB_ID"] = "7e64e319657a9516ec78490da03edccb"

            with tempfile.TemporaryDirectory() as tmp:
                db_path = Path(tmp) / "data" / "media_medic.db"
                init_db(db_path)

                # 1. Trigger Music FullRefresh -> verify MediaBrowser Token & query params
                res_music = trigger_jellyfin_refresh(scope="music", db_path=db_path)
                res_dict = res_music.model_dump() if hasattr(res_music, "model_dump") else res_music
                self.assertTrue(res_dict["ok"])
                self.assertEqual(res_dict["library_id"], "7e64e319657a9516ec78490da03edccb")
                self.assertEqual(res_dict["target"], "music_library")

                post_reqs = [r for r in mock_jf.requests if r["method"] == "POST"]
                self.assertEqual(len(post_reqs), 1)
                req = post_reqs[0]
                self.assertEqual(req["auth"], 'MediaBrowser Token="test-jf-secret-key"')
                self.assertEqual(req["path"], "/Items/7e64e319657a9516ec78490da03edccb/Refresh")
                self.assertEqual(req["query"].get("Recursive"), ["true"])
                self.assertEqual(req["query"].get("MetadataRefreshMode"), ["FullRefresh"])
                self.assertEqual(req["query"].get("ImageRefreshMode"), ["Default"])
                self.assertEqual(req["query"].get("ReplaceAllMetadata"), ["true"])
                self.assertEqual(req["query"].get("ReplaceAllImages"), ["false"])

                # 2. Trigger Movies scope -> discovers movies-lib-01 via VirtualFolders
                res_movies = trigger_jellyfin_refresh(scope="movies", db_path=db_path)
                mov_dict = res_movies.model_dump() if hasattr(res_movies, "model_dump") else res_movies
                self.assertTrue(mov_dict["ok"])
                self.assertEqual(mov_dict["library_id"], "movies-lib-01")

                # 3. Poll live ScheduledTasks (Running 42.5%)
                polled = poll_jellyfin_scan_status()
                self.assertTrue(polled["reachable"])
                self.assertEqual(polled["state"], "Running")
                self.assertEqual(polled["progress_pct"], 42.5)

                # 4. Control4 dirty increment & mark-scanned reset
                root = Path(tmp) / "music"
                t1 = root / "A" / "B" / "01.flac"
                _make_flac_file(t1, artist="A", album_artist="Old", album="B", title="T")
                start_music_apply_job(
                    db_path=db_path,
                    music_root=root,
                    items=[{"path": str(t1), "tags": {"album_artist": "A"}}],
                    trigger_jellyfin_refresh_flag=True,
                    wait=True,
                )
                with db_session(db_path) as conn:
                    st_before = build_sync_status_payload(conn, poll_jellyfin=True)
                    self.assertEqual(st_before["control4_dirty_count"], 1)
                    self.assertEqual(st_before["jellyfin_scan_state"], "Running")
                    self.assertEqual(st_before["jellyfin_scan_progress_pct"], 42.5)

                ack = mark_control4_scanned(db_path=db_path)
                self.assertTrue(ack["ok"])
                self.assertEqual(ack["control4_dirty_count"], 0)
                self.assertFalse(ack["control4_dirty"])
                self.assertIsNotNone(ack["control4_last_ack_at"])

                with db_session(db_path) as conn:
                    st_after = build_sync_status_payload(conn, poll_jellyfin=False)
                    self.assertEqual(st_after["control4_dirty_count"], 0)
                    self.assertFalse(st_after["control4_dirty"])
        finally:
            mock_jf.stop()
            for k, v in prev_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_finding_apply_and_relocate_move_reversal_on_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "music"
            db_path = Path(tmp) / "data" / "media_medic.db"
            init_db(db_path)

            orig_path = root / "Unsorted" / "Old Folder" / "01 - Track.flac"
            moved_path = root / "Beck" / "Guero (2005)" / "01 - Track.flac"
            orig_bytes = _make_flac_file(
                orig_path,
                artist="Beck",
                album_artist="Wrong AA",
                album="Old Album",
                title="E-Pro",
                track_no=1,
                year=2005,
                mb_album_id="mb-guero-old",
            )

            with db_write_session(db_path) as wconn:
                fcur = wconn.execute(
                    """
                    INSERT INTO music_folders (
                        rel_path, abs_path, folder_name, role, cluster_root_rel_path, scanned_at
                    ) VALUES ('Unsorted/Old Folder', ?, 'Old Folder',
                              'ALBUM_ROOT', 'Unsorted/Old Folder', '2026-01-01T00:00:00Z')
                    """,
                    (orig_path.parent.as_posix(),),
                )
                folder_id = int(fcur.lastrowid)
                tcur = wconn.execute(
                    """
                    INSERT INTO music_tracks (
                        folder_id, cluster_root_rel_path, path, rel_path, filename, format,
                        artist, album_artist, album, title, track_no, disc_no, year,
                        mtime, file_size, scanned_at
                    ) VALUES (?, 'Unsorted/Old Folder', ?, 'Unsorted/Old Folder/01 - Track.flac',
                              '01 - Track.flac', 'flac', 'Beck', 'Wrong AA', 'Old Album', 'E-Pro',
                              1, 1, 2005, 1.0, 100, '2026-01-01T00:00:00Z')
                    """,
                    (folder_id, orig_path.resolve().as_posix()),
                )
                track_id = int(tcur.lastrowid)
                acur = wconn.execute(
                    """
                    INSERT INTO music_audit_findings (
                        folder_id, track_id, finding_type, detector_code, severity,
                        summary, proposed_diff_json, status, created_at, fingerprint
                    ) VALUES (?, ?, 'SINGLE_ARTIST_AA_MISMATCH', 'SINGLE_ARTIST_AA_MISMATCH', 'HIGH',
                              'Fix Beck album_artist', ?, 'open', '2026-01-01T00:00:00Z', 'fp-beck-1')
                    """,
                    (
                        folder_id,
                        track_id,
                        json.dumps({"proposed_album_artist": "Beck", "proposed_album": "Guero"}),
                    ),
                )
                finding_id = int(acur.lastrowid)

            # 1. Apply finding_id -> resolves finding and updates tags
            applied_f = start_music_apply_job(
                db_path=db_path,
                music_root=root,
                finding_ids=[finding_id],
                trigger_jellyfin_refresh_flag=False,
                wait=True,
            )
            self.assertEqual(applied_f["succeeded_items"], 1)
            with db_session(db_path) as conn:
                st = conn.execute(
                    "SELECT status FROM music_audit_findings WHERE id = ?", (finding_id,)
                ).fetchone()
                self.assertEqual(st["status"], "resolved")

            # Rollback reopens finding and restores exact original bytes
            rb_f = rollback_music_batch(applied_f["batch_id"], db_path=db_path, music_root=root)
            assert rb_f is not None
            self.assertEqual(rb_f["reopened_findings_count"], 1)
            self.assertEqual(orig_path.read_bytes(), orig_bytes)
            with db_session(db_path) as conn:
                st = conn.execute(
                    "SELECT status FROM music_audit_findings WHERE id = ?", (finding_id,)
                ).fetchone()
                self.assertEqual(st["status"], "open")

            # 2. Apply with explicit relocate_files=True -> moves file, then rollback moves it back cleanly
            applied_mv = start_music_apply_job(
                db_path=db_path,
                music_root=root,
                items=[
                    {
                        "path": str(orig_path),
                        "target_path": str(moved_path),
                        "tags": {"album_artist": "Beck", "album": "Guero"},
                    }
                ],
                relocate_files=True,
                trigger_jellyfin_refresh_flag=False,
                wait=True,
            )
            self.assertEqual(applied_mv["succeeded_items"], 1)
            self.assertTrue(moved_path.is_file())
            self.assertFalse(orig_path.exists())

            rb_mv = rollback_music_batch(applied_mv["batch_id"], db_path=db_path, music_root=root)
            assert rb_mv is not None
            self.assertEqual(rb_mv["restored_moves_count"], 1)
            self.assertTrue(orig_path.is_file())
            self.assertFalse(moved_path.exists())
            self.assertEqual(orig_path.read_bytes(), orig_bytes)

    @unittest.skipIf(TestClient is None or fastapi_app is None, "FastAPI TestClient not installed in stdlib-only runtime")
    def test_fastapi_pass3_endpoints_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "music"
            db_path = Path(tmp) / "data" / "media_medic.db"
            t1 = root / "Artist" / "Album" / "01 - One.flac"
            t2 = root / "Artist" / "Album" / "02 - Two.flac"
            t3 = root / "Artist" / "Album" / "03 - Three.mp3"
            orig1 = _make_flac_file(t1, artist="Artist", album_artist="Bad", album="Bad", title="One", mb_album_id="mb-1")
            orig2 = _make_flac_file(t2, artist="Artist", album_artist="Bad", album="Bad", title="Two", mb_album_id="mb-2")
            orig3 = _make_id3v24_mp3(t3, artist="Artist", album_artist="Bad", album="Bad", title="Three", mb_album_id="mb-3")

            prev_db = os.environ.get("MEDIA_MEDIC_DB_PATH")
            prev_root = os.environ.get("MUSIC_ROOT")
            try:
                os.environ["MEDIA_MEDIC_DB_PATH"] = str(db_path)
                os.environ["MUSIC_ROOT"] = str(root)
                init_db(db_path)

                with TestClient(fastapi_app) as client:
                    apply_res = client.post(
                        "/api/music/apply?wait=true",
                        json={
                            "description": "API 3-track test",
                            "trigger_jellyfin_refresh": False,
                            "items": [
                                {"path": str(t1), "tags": {"album_artist": "Artist", "album": "Album"}},
                                {"path": str(t2), "tags": {"album_artist": "Artist", "album": "Album"}},
                                {"path": str(t3), "tags": {"album_artist": "Artist", "album": "Album"}},
                            ],
                        },
                    )
                    self.assertEqual(apply_res.status_code, 200)
                    batch = apply_res.json()
                    batch_id = batch["batch_id"]
                    job_id = batch["job_id"]
                    self.assertEqual(batch["succeeded_items"], 3)

                    job_res = client.get(f"/api/music/jobs/{job_id}")
                    self.assertEqual(job_res.status_code, 200)
                    self.assertEqual(job_res.json()["status"], "completed")

                    list_res = client.get("/api/music/rollback")
                    self.assertEqual(list_res.status_code, 200)
                    self.assertEqual(list_res.json()["total"], 1)

                    sync_res = client.get("/api/sync/status")
                    self.assertEqual(sync_res.status_code, 200)
                    self.assertEqual(sync_res.json()["control4_dirty_count"], 3)

                    ack_res = client.post("/api/sync/control4/mark-scanned")
                    self.assertEqual(ack_res.status_code, 200)
                    self.assertEqual(ack_res.json()["control4_dirty_count"], 0)

                    rb_res = client.post(f"/api/music/rollback/{batch_id}")
                    self.assertEqual(rb_res.status_code, 200)
                    self.assertEqual(rb_res.json()["batch"]["status"], "rolled_back")
                    self.assertEqual(t1.read_bytes(), orig1)
                    self.assertEqual(t2.read_bytes(), orig2)
                    self.assertEqual(t3.read_bytes(), orig3)
            finally:
                if prev_db is None:
                    os.environ.pop("MEDIA_MEDIC_DB_PATH", None)
                else:
                    os.environ["MEDIA_MEDIC_DB_PATH"] = prev_db
                if prev_root is None:
                    os.environ.pop("MUSIC_ROOT", None)
                else:
                    os.environ["MUSIC_ROOT"] = prev_root


if __name__ == "__main__":
    unittest.main()
