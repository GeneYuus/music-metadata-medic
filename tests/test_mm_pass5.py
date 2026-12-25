from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from backend.arr_client import handle_radarr_webhook, handle_sonarr_webhook
from backend.config import get_settings
from backend.db import init_db
from backend.ffmpeg_planner import (
    build_ffmpeg_command,
    resolve_target_output_path,
)
from backend.video_auditor import (
    compute_disk_preflight,
    inspect_and_upsert_video_file,
    run_ffprobe,
)
from backend.video_worker import (
    InsufficientDiskSpaceError,
    VerificationError,
    VideoJobWorker,
    delete_job_backup,
    enqueue_video_jobs,
    get_video_job,
    list_video_jobs,
    rollback_video_job,
    safe_cross_drive_swap,
    verify_remux_output,
)


def _has_ffmpeg_and_ffprobe() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _video_stream_md5(path: Path) -> str:
    """Compute bit-exact MD5 hash of primary video stream packets (verifies -c:v copy)."""
    proc = subprocess.run(
        [
            shutil.which("ffmpeg") or "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-map",
            "0:v:0",
            "-c:v",
            "copy",
            "-f",
            "md5",
            "-",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _create_synthetic_foreign_mkv(dest: Path) -> None:
    """
    Create a real multi-track synthetic MKV with:
      - Stream 0: H.264 320x180 video (3s)
      - Stream 1: Embedded MJPEG cover art image (should be stripped)
      - Stream 2: Japanese 5.1 FLAC lossless audio (origin_lang=jpn)
      - Stream 3: English 5.1 FLAC lossless audio (eng dub)
      - Stream 4: French 2.0 AAC dub (should be stripped)
      - Stream 5: English SRT subtitle (should be kept)
      - Stream 6: Japanese SRT subtitle (should be stripped)
    """
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    tmp_dir = dest.parent / "_synth_build"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    cover_jpg = tmp_dir / "cover.jpg"
    eng_srt = tmp_dir / "eng.srt"
    jpn_srt = tmp_dir / "jpn.srt"

    try:
        # 1. Tiny JPEG cover image
        subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=blue:s=160x90:d=1",
                "-frames:v",
                "1",
                str(cover_jpg),
            ],
            check=True,
        )
        eng_srt.write_text(
            "1\n00:00:00,200 --> 00:00:02,000\nHello from Media Medic.\n",
            encoding="utf-8",
        )
        jpn_srt.write_text(
            "1\n00:00:00,200 --> 00:00:02,000\nKonnichiwa.\n",
            encoding="utf-8",
        )

        # 2. Mux multi-track MKV
        cmd = [
            ffmpeg,
            "-hide_banner",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=3:size=320x180:rate=24",
            "-i",
            str(cover_jpg),
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=3:sample_rate=48000",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=550:duration=3:sample_rate=48000",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=660:duration=3:sample_rate=48000",
            "-i",
            str(eng_srt),
            "-i",
            str(jpn_srt),
            "-filter_complex",
            "[2:a]aformat=channel_layouts=5.1[jpn51];[3:a]aformat=channel_layouts=5.1[eng51];[4:a]aformat=channel_layouts=stereo[fra20]",
            "-map",
            "0:v:0",
            "-map",
            "1:v:0",
            "-map",
            "[jpn51]",
            "-map",
            "[eng51]",
            "-map",
            "[fra20]",
            "-map",
            "5:0",
            "-map",
            "6:0",
            "-c:v:0",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "ultrafast",
            "-c:v:1",
            "mjpeg",
            "-disposition:v:0",
            "default+forced",
            "-disposition:v:1",
            "attached_pic",
            "-c:a:0",
            "flac",
            "-metadata:s:a:0",
            "language=jpn",
            "-metadata:s:a:0",
            "title=Japanese Lossless 5.1",
            "-disposition:a:0",
            "default",
            "-c:a:1",
            "flac",
            "-metadata:s:a:1",
            "language=eng",
            "-metadata:s:a:1",
            "title=English Dub 5.1",
            "-disposition:a:1",
            "0",
            "-c:a:2",
            "aac",
            "-b:a:2",
            "128k",
            "-metadata:s:a:2",
            "language=fra",
            "-metadata:s:a:2",
            "title=French Dub 2.0",
            "-disposition:a:2",
            "0",
            "-c:s",
            "subrip",
            "-metadata:s:s:0",
            "language=eng",
            "-metadata:s:s:0",
            "title=English SRT",
            "-disposition:s:0",
            "default",
            "-metadata:s:s:1",
            "language=jpn",
            "-metadata:s:s:1",
            "title=Japanese SRT",
            "-disposition:s:s:1",
            "0",
            str(dest),
        ]
        subprocess.run(cmd, check=True)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _create_simple_english_mkv(dest: Path) -> None:
    """Create a small real English MKV with lossless 5.1 FLAC + no stereo AAC (needs remux)."""
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=2:size=320x180:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2:sample_rate=48000",
            "-filter_complex",
            "[1:a]aformat=channel_layouts=5.1[eng51]",
            "-map",
            "0:v:0",
            "-map",
            "[eng51]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "ultrafast",
            "-c:a",
            "flac",
            "-metadata:s:a:0",
            "language=eng",
            str(dest),
        ],
        check=True,
    )


class _MockHttpResponse:
    def __init__(self, status_code: int = 200, payload: Any = None) -> None:
        self.status_code = status_code
        self._payload = payload if payload is not None else {}

    def json(self) -> Any:
        return self._payload


class _RecordingHttpClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def get(self, url: str, headers: dict[str, str] | None = None, params: dict[str, str] | None = None):
        self.calls.append({"method": "GET", "url": url, "headers": headers or {}, "params": params or {}})
        if url.endswith("/Library/VirtualFolders"):
            return _MockHttpResponse(
                200,
                [
                    {"Name": "Movies", "CollectionType": "movies", "ItemId": "movies-lib-001"},
                    {"Name": "TV Shows", "CollectionType": "tvshows", "ItemId": "tv-lib-002"},
                ],
            )
        return _MockHttpResponse(200, [])

    def post(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        json: Any = None,
    ):
        self.calls.append(
            {"method": "POST", "url": url, "headers": headers or {}, "params": params or {}, "json": json}
        )
        return _MockHttpResponse(204 if "/Items/" in url else 201, {"id": 901})

    def close(self) -> None:
        pass


class TestMmPass5VideoWorker(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.movies_dir = self.root / "movies"
        self.tv_dir = self.root / "tv"
        self.staging_dir = self.root / "staging"
        self.movies_dir.mkdir(parents=True)
        self.tv_dir.mkdir(parents=True)
        self.staging_dir.mkdir(parents=True)
        self.db_path = self.root / "media_medic.db"
        self.env_patch = patch.dict(
            os.environ,
            {
                "MEDIA_MEDIC_DB_PATH": str(self.db_path),
                "MOVIES_ROOT": str(self.movies_dir),
                "TV_ROOT": str(self.tv_dir),
                "STAGING_ROOT": str(self.staging_dir),
                "ALWAYS_USE_STAGING": "true",
                "STAGING_SPACE_MULTIPLIER": "2.1",
                "MIN_FREE_SPACE_MULTIPLIER": "1.15",
                "JELLYFIN_URL": "http://jellyfin:8096",
                "JELLYFIN_API_KEY": "jf-test-key",
                "RADARR_URL": "http://radarr:7878",
                "RADARR_API_KEY": "radarr-test-key",
                "SONARR_URL": "http://sonarr:8989",
                "SONARR_API_KEY": "sonarr-test-key",
                "ARR_AUTO_REMUX_ON_IMPORT": "true",
            },
        )
        self.env_patch.start()
        init_db(self.db_path)

    def tearDown(self) -> None:
        self.env_patch.stop()
        self._tmp.cleanup()

    @unittest.skipUnless(_has_ffmpeg_and_ffprobe(), "ffmpeg/ffprobe required for synthetic MKV test")
    def test_synthetic_foreign_mkv_remux_copy_video_strip_cover_notify_no_loop_and_rollback(self) -> None:
        movie_dir = self.movies_dir / "Seven Samurai (1954)"
        movie_dir.mkdir(parents=True)
        movie_file = movie_dir / "Seven.Samurai.1954.mkv"
        _create_synthetic_foreign_mkv(movie_file)

        orig_file_sha = _sha256_file(movie_file)
        orig_video_md5 = _video_stream_md5(movie_file)
        orig_size = movie_file.stat().st_size

        # 1. Ingest via Radarr webhook with Japanese origin + radarr_movie_id
        webhook_res = handle_radarr_webhook(
            {
                "eventType": "Download",
                "movie": {
                    "id": 777,
                    "tmdbId": 346,
                    "title": "Seven Samurai",
                    "year": 1954,
                    "originalTitle": "Shichinin no Samurai",
                    "originalLanguage": {"id": 8, "name": "Japanese"},
                },
                "movieFile": {
                    "path": "/movies/Seven Samurai (1954)/Seven.Samurai.1954.mkv",
                },
            },
            db_path=self.db_path,
            settings=get_settings(),
        )
        self.assertTrue(webhook_res["ok"])
        self.assertEqual(webhook_res["origin_lang"], "jpn")
        self.assertTrue(webhook_res["is_foreign_film"])
        self.assertEqual(webhook_res["roku_status"], "REMUX_AUDIO_ONLY")
        video_id = int(webhook_res["video_file_id"])

        # Auto-remux job was enqueued (or enqueue explicitly)
        listed = list_video_jobs(db_path=self.db_path)
        self.assertGreaterEqual(listed["total"], 1)
        job_id = int(listed["items"][0]["id"])

        # 2. Run the worker on this job with mocked Jellyfin + Radarr clients
        jf_mock = _RecordingHttpClient()
        arr_mock = _RecordingHttpClient()
        worker = VideoJobWorker()
        completed = asyncio.run(
            worker.process_job(
                job_id,
                db_path=self.db_path,
                settings=get_settings(),
                jellyfin_client=jf_mock,
                arr_http_client=arr_mock,
            )
        )

        self.assertEqual(completed["status"], "completed", msg=completed.get("error_message"))
        self.assertEqual(completed["stage"], "done")
        self.assertEqual(completed["progress_pct"], 100.0)
        self.assertTrue(completed["used_staging"])
        self.assertTrue(completed["jellyfin_notified"])
        self.assertTrue(completed["arr_notified"])
        self.assertIn("-c:v", completed["ffmpeg_cmd"])
        c_v_idx = completed["ffmpeg_cmd"].index("-c:v")
        self.assertEqual(completed["ffmpeg_cmd"][c_v_idx + 1], "copy")

        # Staging work path was under /staging/work/ and backup exists under /staging/backups/<job_id>/
        self.assertTrue(
            str(completed["staging_temp_path"]).startswith((self.staging_dir / "work").as_posix())
        )
        backup_path = Path(str(completed["backup_path"]))
        self.assertTrue(backup_path.is_file())
        self.assertEqual(backup_path.parent, self.staging_dir / "backups" / str(job_id))
        self.assertEqual(completed["backup_size_bytes"], orig_size)
        self.assertEqual(_sha256_file(backup_path), orig_file_sha)

        # 3. Verify output MKV preserves video bit-for-bit, strips MJPEG cover, keeps JPN + ENG 5.1/2.0 + ENG SRT
        after_video_md5 = _video_stream_md5(movie_file)
        self.assertEqual(after_video_md5, orig_video_md5)

        probed = run_ffprobe(movie_file)
        streams = probed["streams"]
        v_streams = [s for s in streams if s.get("codec_type") == "video"]
        a_streams = [s for s in streams if s.get("codec_type") == "audio"]
        s_streams = [s for s in streams if s.get("codec_type") == "subtitle"]

        self.assertEqual(len(v_streams), 1)  # MJPEG cover stripped
        self.assertEqual(v_streams[0]["codec_name"], "h264")
        self.assertEqual(v_streams[0]["disposition"].get("default"), 1)
        self.assertEqual(v_streams[0]["disposition"].get("forced"), 0)

        # Expected 4 audio streams: jpn ac3 5.1, jpn aac 2.0, eng ac3 5.1, eng aac 2.0 (French stripped)
        self.assertEqual(len(a_streams), 4)
        a_langs = [s["tags"]["language"] for s in a_streams]
        a_codecs = [s["codec_name"] for s in a_streams]
        self.assertEqual(a_langs, ["jpn", "jpn", "eng", "eng"])
        self.assertEqual(a_codecs, ["ac3", "aac", "ac3", "aac"])
        self.assertEqual(a_streams[0]["disposition"].get("default"), 1)
        for extra in a_streams[1:]:
            self.assertEqual(extra["disposition"].get("default"), 0)

        # Expected 1 English SRT subtitle with default=0 (Japanese SRT stripped)
        self.assertEqual(len(s_streams), 1)
        self.assertEqual(s_streams[0]["tags"]["language"], "eng")
        self.assertEqual(s_streams[0]["disposition"].get("default"), 0)

        # 4. Verify mocked Radarr RescanMovie & Jellyfin Refresh calls
        arr_posts = [c for c in arr_mock.calls if c["method"] == "POST"]
        self.assertEqual(len(arr_posts), 1)
        self.assertTrue(arr_posts[0]["url"].endswith("/api/v3/command"))
        self.assertEqual(arr_posts[0]["json"], {"name": "RescanMovie", "movieId": 777})

        jf_posts = [c for c in jf_mock.calls if c["method"] == "POST"]
        self.assertEqual(len(jf_posts), 1)
        self.assertIn("/Items/movies-lib-001/Refresh", jf_posts[0]["url"])
        self.assertEqual(
            jf_posts[0]["params"],
            {"MetadataRefreshMode": "Default", "ReplaceAllMetadata": "false"},
        )

        # 5. Verify webhook loop prevention (Download with unchanged swapped mtime + Rename both ignored)
        loop_download = handle_radarr_webhook(
            {
                "eventType": "Download",
                "movie": {"id": 777, "title": "Seven Samurai", "originalLanguage": {"name": "Japanese"}},
                "movieFile": {"path": "/movies/Seven Samurai (1954)/Seven.Samurai.1954.mkv"},
            },
            db_path=self.db_path,
            settings=get_settings(),
        )
        self.assertTrue(loop_download.get("loop_suppressed"))
        self.assertIsNone(loop_download.get("auto_remux_job_id"))
        self.assertEqual(loop_download.get("action_taken"), "ignored_post_swap_mtime")

        loop_rename = handle_radarr_webhook(
            {
                "eventType": "Rename",
                "movie": {"id": 777, "title": "Seven Samurai", "originalLanguage": {"name": "Japanese"}},
                "movieFile": {"path": "/movies/Seven Samurai (1954)/Seven.Samurai.1954.mkv"},
            },
            db_path=self.db_path,
            settings=get_settings(),
        )
        self.assertTrue(loop_rename.get("loop_suppressed"))
        self.assertIsNone(loop_rename.get("auto_remux_job_id"))
        self.assertEqual(loop_rename.get("action_taken"), "ignored_rename_loop_guard")

        # 6. Verify 1-click rollback restores exact original file & notifies Jellyfin + Radarr
        jf_rb = _RecordingHttpClient()
        arr_rb = _RecordingHttpClient()
        rb_res = rollback_video_job(
            job_id,
            db_path=self.db_path,
            settings=get_settings(),
            jellyfin_client=jf_rb,
            arr_http_client=arr_rb,
        )
        self.assertTrue(rb_res["ok"])
        self.assertEqual(rb_res["job"]["status"], "rolled_back")
        self.assertEqual(_sha256_file(movie_file), orig_file_sha)
        self.assertFalse(backup_path.exists())
        self.assertEqual(len([c for c in arr_rb.calls if c["method"] == "POST"]), 1)
        self.assertEqual(len([c for c in jf_rb.calls if c["method"] == "POST"]), 1)

    @unittest.skipUnless(_has_ffmpeg_and_ffprobe(), "ffmpeg/ffprobe required for staging test")
    def test_always_use_staging_default_swap_order_and_insufficient_space_abort(self) -> None:
        movie_file = self.movies_dir / "Small Film (2024)" / "Small.Film.2024.mkv"
        movie_file.parent.mkdir(parents=True)
        _create_simple_english_mkv(movie_file)
        file_size = movie_file.stat().st_size

        inspected = inspect_and_upsert_video_file(
            movie_file,
            library_type="movie",
            library_root=self.movies_dir,
            db_path=self.db_path,
            settings=get_settings(),
            arr_metadata={"arr_original_language": "English", "arr_source": "radarr"},
        )
        video_id = int(inspected["video"]["id"])

        # 1. Default ALWAYS_USE_STAGING=True routes even small files to /staging
        preflight_default = compute_disk_preflight(movie_file, file_size, settings=get_settings())
        self.assertTrue(preflight_default["always_use_staging"])
        self.assertTrue(preflight_default["use_staging_swap"])
        self.assertEqual(preflight_default["staging_required_bytes"], int(file_size * 2.1))

        # 2. If /staging has < 2.1 * source_size, enqueue aborts cleanly with INSUFFICIENT_DISK_SPACE
        low_usage = shutil.disk_usage(str(self.staging_dir))._replace(free=int(file_size * 1.5))
        with patch("backend.video_auditor.shutil.disk_usage", return_value=low_usage):
            with self.assertRaises(InsufficientDiskSpaceError) as ctx:
                enqueue_video_jobs(
                    [video_id],
                    db_path=self.db_path,
                    settings=get_settings(),
                    notify_worker=False,
                )
            self.assertEqual(ctx.exception.error_code, "INSUFFICIENT_DISK_SPACE")
            self.assertEqual(ctx.exception.preflight["error_code"], "INSUFFICIENT_DISK_SPACE")

        # No job created when preflight fails
        self.assertEqual(list_video_jobs(db_path=self.db_path)["total"], 0)

        # 3. Verify opt-out ALWAYS_USE_STAGING=False uses target drive when >= 1.15x free
        with patch.dict(os.environ, {"ALWAYS_USE_STAGING": "false"}):
            pf_opt_out = compute_disk_preflight(movie_file, file_size, settings=get_settings())
            self.assertFalse(pf_opt_out["always_use_staging"])
            self.assertFalse(pf_opt_out["use_staging_swap"])

        # 4. Verify safe_cross_drive_swap moves original off D: to /staging/backups/ BEFORE moving output onto D:
        move_order: list[tuple[str, str]] = []
        from backend import video_worker as vw_mod

        real_move = vw_mod._move_file_exdev_safe

        def _spy_move(src: Path, dst: Path) -> None:
            move_order.append((src.as_posix(), dst.as_posix()))
            real_move(src, dst)

        work_file = self.staging_dir / "work" / "99.roku.mkv"
        work_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(movie_file, work_file)

        with patch.object(vw_mod, "_move_file_exdev_safe", side_effect=_spy_move):
            swap_res = safe_cross_drive_swap(
                job_id=99,
                source_path=movie_file,
                work_output_path=work_file,
                target_output_path=movie_file,
                staging_root=self.staging_dir,
                allowed_media_roots=[self.movies_dir, self.tv_dir],
            )

        self.assertEqual(len(move_order), 2)
        # First move: source on D: -> /staging/backups/99/<filename>
        self.assertEqual(move_order[0][0], movie_file.resolve().as_posix())
        self.assertIn("/staging/backups/99/", move_order[0][1])
        # Second move: /staging/work/99.roku.mkv -> D:
        self.assertEqual(move_order[1][0], work_file.resolve().as_posix())
        self.assertEqual(move_order[1][1], movie_file.resolve().as_posix())
        self.assertTrue(Path(swap_res["backup_path"]).is_file())

    def test_foreign_film_guard_aborts_swap_if_origin_language_missing(self) -> None:
        fake_out = self.staging_dir / "work" / "bad_foreign.roku.mkv"
        fake_out.parent.mkdir(parents=True, exist_ok=True)
        fake_out.write_bytes(b"x" * 2048)

        def _fake_probe(_path: Path) -> dict[str, Any]:
            return {
                "format": {"format_name": "matroska", "duration": "120.0", "size": "2048"},
                "streams": [
                    {"index": 0, "codec_type": "video", "codec_name": "h264"},
                    {"index": 1, "codec_type": "audio", "codec_name": "ac3", "channels": 6, "tags": {"language": "eng"}},
                    {"index": 2, "codec_type": "audio", "codec_name": "aac", "channels": 2, "tags": {"language": "eng"}},
                ],
            }

        with self.assertRaises(VerificationError) as ctx:
            verify_remux_output(
                output_path=fake_out,
                source_size_bytes=4096,
                source_duration_sec=120.0,
                expected_audio_count=2,
                is_foreign_film=True,
                origin_lang="jpn",
                exit_code=0,
                probe_fn=_fake_probe,
            )
        self.assertEqual(ctx.exception.error_code, "FOREIGN_LANGUAGE_GUARD_FAILED")

    def test_opt_in_transcode_cpu_default_container_policy_and_htpc_lossless(self) -> None:
        # Container policy: keep .mkv and .mp4; remux .avi and .ts to .mkv
        self.assertEqual(resolve_target_output_path(Path("/media/movies/a.mkv")), Path("/media/movies/a.mkv"))
        self.assertEqual(resolve_target_output_path(Path("/media/movies/b.mp4")), Path("/media/movies/b.mp4"))
        self.assertEqual(resolve_target_output_path(Path("/media/movies/c.avi")), Path("/media/movies/c.mkv"))
        self.assertEqual(resolve_target_output_path(Path("/media/movies/d.ts")), Path("/media/movies/d.mkv"))

        # Opt-in transcode plan (1080p VC-1)
        plan_1080 = {
            "roku_status": "VIDEO_TRANSCODE_NEEDED",
            "video_transcode_needed": True,
            "origin": {"origin_lang": "eng", "is_foreign_film": False, "review_required": False},
            "before_streams": [{"stream_index": 0, "codec_type": "video", "codec_name": "vc1"}],
            "after_plan": {
                "video": [{"source_stream_index": 0, "codec_name": "vc1", "width": 1920, "height": 1080}],
                "audio": [
                    {"role": "surround_5_1", "action": "CONVERT_AC3_5_1", "source_stream_index": 1, "target_codec": "ac3", "target_channels": 6, "language": "eng"},
                    {"role": "stereo_2_0", "action": "DOWNMIX_AAC_2_0", "source_stream_index": 1, "target_codec": "aac", "target_channels": 2, "language": "eng"},
                    {"role": "lossless_htpc", "action": "COPY", "source_stream_index": 1, "target_codec": "truehd", "target_channels": 6, "language": "eng"},
                ],
                "subtitles": [],
            },
        }

        # Refused without explicit opt-in
        with self.assertRaises(ValueError):
            build_ffmpeg_command(
                plan=plan_1080,
                source_path=Path("/media/movies/vc1.mkv"),
                output_path=Path("/staging/work/1.roku.mkv"),
                allow_video_transcode=False,
            )

        # Default CPU 1080p uses libx264 + HTPC lossless placed last with disposition 0
        spec_1080 = build_ffmpeg_command(
            plan=plan_1080,
            source_path=Path("/media/movies/vc1.mkv"),
            output_path=Path("/staging/work/1.roku.mkv"),
            allow_video_transcode=True,
            hw_accel="cpu",
        )
        cmd_1080 = list(spec_1080.cmd)
        self.assertEqual(spec_1080.video_mode, "transcode_h264")
        self.assertIn("libx264", cmd_1080)
        self.assertIn("4.1", cmd_1080)
        self.assertIn("-disposition:a:0", cmd_1080)
        self.assertEqual(cmd_1080[cmd_1080.index("-disposition:a:2") + 1], "0")
        self.assertEqual(cmd_1080[cmd_1080.index("-c:a:2") + 1], "copy")

        # 4K HDR10 default CPU uses libx265 yuv420p10le + HDR10 color metadata
        plan_4k = {
            **plan_1080,
            "after_plan": {
                **plan_1080["after_plan"],
                "video": [
                    {
                        "source_stream_index": 0,
                        "codec_name": "vc1",
                        "width": 3840,
                        "height": 2160,
                        "color_transfer": "smpte2084",
                        "color_primaries": "bt2020",
                    }
                ],
            },
        }
        spec_4k = build_ffmpeg_command(
            plan=plan_4k,
            source_path=Path("/media/movies/uhd.mkv"),
            output_path=Path("/staging/work/2.roku.mkv"),
            allow_video_transcode=True,
            hw_accel="cpu",
        )
        self.assertEqual(spec_4k.video_mode, "transcode_hevc")
        self.assertIn("libx265", spec_4k.cmd)
        self.assertIn("yuv420p10le", spec_4k.cmd)
        self.assertIn("smpte2084", spec_4k.cmd)

        # Optional NVENC toggle works
        spec_nvenc = build_ffmpeg_command(
            plan=plan_4k,
            source_path=Path("/media/movies/uhd.mkv"),
            output_path=Path("/staging/work/3.roku.mp4"),
            allow_video_transcode=True,
            hw_accel="nvenc",
        )
        self.assertIn("hevc_nvenc", spec_nvenc.cmd)
        self.assertIn("+faststart", spec_nvenc.cmd)

    @unittest.skipUnless(_has_ffmpeg_and_ffprobe(), "ffmpeg/ffprobe required for cancel/backup/sonarr test")
    def test_cancel_manual_backup_delete_and_sonarr_rescan_series(self) -> None:
        ep_dir = self.tv_dir / "Dark (2017)" / "Season 01"
        ep_dir.mkdir(parents=True)
        ep_file = ep_dir / "Dark - S01E01.mkv"
        _create_simple_english_mkv(ep_file)
        orig_sha = _sha256_file(ep_file)

        # Ingest via Sonarr webhook with AUTO_REMUX disabled so we can control enqueue/cancel
        with patch.dict(os.environ, {"ARR_AUTO_REMUX_ON_IMPORT": "false"}):
            res = handle_sonarr_webhook(
                {
                    "eventType": "Download",
                    "series": {
                        "id": 42,
                        "tvdbId": 334824,
                        "title": "Dark",
                        "year": 2017,
                        "originalLanguage": {"name": "English"},
                    },
                    "episodes": [{"seasonNumber": 1, "episodeNumber": 1, "title": "Secrets"}],
                    "episodeFile": {"id": 500, "path": "/tv/Dark (2017)/Season 01/Dark - S01E01.mkv"},
                },
                db_path=self.db_path,
                settings=get_settings(),
            )
        vid = int(res["video_file_id"])

        # 1. Enqueue and gracefully cancel while queued
        enq1 = enqueue_video_jobs([vid], db_path=self.db_path, settings=get_settings(), notify_worker=False)
        job1_id = int(enq1["jobs"][0]["id"])
        worker = VideoJobWorker()
        cancelled = asyncio.run(worker.cancel_job(job1_id, db_path=self.db_path, settings=get_settings()))
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(_sha256_file(ep_file), orig_sha)

        # 2. Enqueue again, process to completion, verify Sonarr RescanSeries, then delete backup manually
        enq2 = enqueue_video_jobs([vid], db_path=self.db_path, settings=get_settings(), notify_worker=False)
        job2_id = int(enq2["jobs"][0]["id"])
        jf_mock = _RecordingHttpClient()
        arr_mock = _RecordingHttpClient()
        done = asyncio.run(
            worker.process_job(
                job2_id,
                db_path=self.db_path,
                settings=get_settings(),
                jellyfin_client=jf_mock,
                arr_http_client=arr_mock,
            )
        )
        self.assertEqual(done["status"], "completed", msg=done.get("error_message"))
        self.assertTrue(done["backup_exists"])
        backup_file = Path(str(done["backup_path"]))
        self.assertTrue(backup_file.is_file())

        arr_posts = [c for c in arr_mock.calls if c["method"] == "POST"]
        self.assertEqual(len(arr_posts), 1)
        self.assertEqual(arr_posts[0]["json"], {"name": "RescanSeries", "seriesId": 42})

        # Delete backup manually to reclaim disk space
        del_res = delete_job_backup(job2_id, db_path=self.db_path, settings=get_settings())
        self.assertTrue(del_res["ok"])
        self.assertGreater(del_res["reclaimed_bytes"], 0)
        self.assertFalse(backup_file.exists())
        refreshed = get_video_job(job2_id, db_path=self.db_path)
        assert refreshed is not None
        self.assertFalse(refreshed["backup_exists"])
        self.assertIsNotNone(refreshed["backup_deleted_at"])


if __name__ == "__main__":
    unittest.main()
