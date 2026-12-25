from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from backend.arr_client import (
    handle_radarr_webhook,
    handle_sonarr_webhook,
    list_arr_events,
    map_arr_path,
    sync_arr_libraries,
    verify_webhook_secret,
)
from backend.config import get_settings
from backend.db import db_session, init_db
from backend.foreign_detector import (
    classify_video_origin,
    normalize_language_code,
    read_nfo_metadata,
)
from backend.video_auditor import (
    compute_disk_preflight,
    get_video_plan,
    inspect_and_upsert_video_file,
    list_video_library,
    override_video_origin,
    scan_video_libraries,
)


def _make_japanese_film_probe() -> dict[str, Any]:
    """Simulated ffprobe JSON for a Japanese film with lossless JPN master + ENG dub + FRA dub + SRT + PGS."""
    return {
        "format": {
            "format_name": "matroska,webm",
            "duration": "7420.5",
            "size": str(28 * 1024**3),
            "bit_rate": "32000000",
        },
        "streams": [
            {
                "index": 0,
                "codec_type": "video",
                "codec_name": "hevc",
                "profile": "Main 10",
                "pix_fmt": "yuv420p10le",
                "width": 3840,
                "height": 2160,
                "level": 153 if False else 51,
                "color_transfer": "smpte2084",
                "color_primaries": "bt2020",
                "disposition": {"default": 1, "forced": 0},
            },
            {
                "index": 1,
                "codec_type": "audio",
                "codec_name": "truehd",
                "channels": 6,
                "channel_layout": "5.1(side)",
                "bit_rate": "3800000",
                "tags": {"language": "jpn", "title": "Japanese TrueHD 5.1"},
                "disposition": {"default": 1},
            },
            {
                "index": 2,
                "codec_type": "audio",
                "codec_name": "dts",
                "profile": "DTS-HD MA",
                "channels": 6,
                "channel_layout": "5.1(side)",
                "bit_rate": "2400000",
                "tags": {"language": "eng", "title": "English Dub DTS-HD MA 5.1"},
                "disposition": {"default": 0},
            },
            {
                "index": 3,
                "codec_type": "audio",
                "codec_name": "ac3",
                "channels": 6,
                "channel_layout": "5.1(side)",
                "bit_rate": "640000",
                "tags": {"language": "fra", "title": "French Dub 5.1"},
                "disposition": {"default": 0},
            },
            {
                "index": 4,
                "codec_type": "subtitle",
                "codec_name": "subrip",
                "tags": {"language": "eng", "title": "English SRT"},
                "disposition": {"default": 1, "forced": 0},
            },
            {
                "index": 5,
                "codec_type": "subtitle",
                "codec_name": "hdmv_pgs_subtitle",
                "tags": {"language": "eng", "title": "English PGS"},
                "disposition": {"default": 0, "forced": 0},
            },
            {
                "index": 6,
                "codec_type": "subtitle",
                "codec_name": "subrip",
                "tags": {"language": "fra", "title": "French SRT"},
                "disposition": {"default": 0, "forced": 0},
            },
        ],
    }


def _make_elf_4k_probe() -> dict[str, Any]:
    """Simulated ffprobe JSON for Elf (2003) 4K HDR10 with stream #50 MJPEG cover, foreign dubs, PGS, 85 Mbps."""
    return {
        "format": {
            "format_name": "matroska,webm",
            "duration": "5820.0",
            "size": str(62 * 1024**3),
            "bit_rate": "85000000",  # > 75 Mbps -> HIGH_BITRATE_ETHERNET_WARN
        },
        "streams": [
            {
                "index": 0,
                "codec_type": "video",
                "codec_name": "hevc",
                "profile": "Main 10",
                "pix_fmt": "yuv420p10le",
                "width": 3840,
                "height": 2160,
                "level": 51,
                "color_transfer": "smpte2084",
                "color_primaries": "bt2020",
                "disposition": {"default": 1, "forced": 0},
            },
            {
                "index": 1,
                "codec_type": "audio",
                "codec_name": "dts",
                "profile": "DTS-HD MA",
                "channels": 6,
                "channel_layout": "5.1(side)",
                "bit_rate": "4100000",
                "tags": {"language": "eng", "title": "English DTS-HD MA 5.1"},
                "disposition": {"default": 1},
            },
            {
                "index": 2,
                "codec_type": "audio",
                "codec_name": "ac3",
                "channels": 6,
                "channel_layout": "5.1(side)",
                "bit_rate": "640000",
                "tags": {"language": "eng", "title": "English Dolby Digital 5.1"},
                "disposition": {"default": 0},
            },
            {
                "index": 3,
                "codec_type": "audio",
                "codec_name": "ac3",
                "channels": 6,
                "channel_layout": "5.1(side)",
                "bit_rate": "448000",
                "tags": {"language": "spa", "title": "Spanish 5.1"},
                "disposition": {"default": 0},
            },
            {
                "index": 4,
                "codec_type": "audio",
                "codec_name": "ac3",
                "channels": 6,
                "channel_layout": "5.1(side)",
                "bit_rate": "448000",
                "tags": {"language": "fra", "title": "French 5.1"},
                "disposition": {"default": 0},
            },
            {
                "index": 5,
                "codec_type": "subtitle",
                "codec_name": "subrip",
                "tags": {"language": "eng", "title": "English"},
                "disposition": {"default": 0, "forced": 0},
            },
            {
                "index": 6,
                "codec_type": "subtitle",
                "codec_name": "subrip",
                "tags": {"language": "eng", "title": "English SDH"},
                "disposition": {"default": 0, "forced": 0, "hearing_impaired": 1},
            },
            {
                "index": 7,
                "codec_type": "subtitle",
                "codec_name": "hdmv_pgs_subtitle",
                "tags": {"language": "eng", "title": "English PGS"},
                "disposition": {"default": 0, "forced": 0},
            },
            {
                "index": 8,
                "codec_type": "subtitle",
                "codec_name": "hdmv_pgs_subtitle",
                "tags": {"language": "spa", "title": "Spanish PGS"},
                "disposition": {"default": 0, "forced": 0},
            },
            {
                "index": 50,
                "codec_type": "video",
                "codec_name": "mjpeg",
                "width": 600,
                "height": 900,
                "disposition": {"attached_pic": 1, "default": 0},
            },
        ],
    }


def _make_und_untracked_probe() -> dict[str, Any]:
    """Untracked file with undetermined ('und') audio language tags."""
    return {
        "format": {
            "format_name": "matroska,webm",
            "duration": "5400.0",
            "size": str(8 * 1024**3),
            "bit_rate": "12000000",
        },
        "streams": [
            {
                "index": 0,
                "codec_type": "video",
                "codec_name": "h264",
                "profile": "High",
                "pix_fmt": "yuv420p",
                "width": 1920,
                "height": 1080,
                "level": 41,
                "disposition": {"default": 1},
            },
            {
                "index": 1,
                "codec_type": "audio",
                "codec_name": "dts",
                "channels": 6,
                "tags": {"language": "und"},
                "disposition": {"default": 1},
            },
            {
                "index": 2,
                "codec_type": "audio",
                "codec_name": "ac3",
                "channels": 2,
                "tags": {"language": "eng"},
                "disposition": {"default": 0},
            },
            {
                "index": 3,
                "codec_type": "subtitle",
                "codec_name": "subrip",
                "tags": {"language": "eng"},
                "disposition": {"default": 0},
            },
        ],
    }


def _make_vc1_incompatible_probe() -> dict[str, Any]:
    """Blu-ray VC-1 video stream that requires explicit user opt-in video transcode."""
    return {
        "format": {
            "format_name": "matroska,webm",
            "duration": "6100.0",
            "size": str(24 * 1024**3),
            "bit_rate": "30000000",
        },
        "streams": [
            {
                "index": 0,
                "codec_type": "video",
                "codec_name": "vc1",
                "width": 1920,
                "height": 1080,
                "disposition": {"default": 1},
            },
            {
                "index": 1,
                "codec_type": "audio",
                "codec_name": "ac3",
                "channels": 6,
                "tags": {"language": "eng"},
                "disposition": {"default": 1},
            },
        ],
    }


class _FakeHttpResp:
    def __init__(self, status_code: int, payload: Any) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> Any:
        return self._payload


class _FakeArrHttpClient:
    def __init__(self, routes: dict[str, Any]) -> None:
        self._routes = routes

    def get(self, url: str, headers: dict[str, str] | None = None) -> _FakeHttpResp:
        if url in self._routes:
            return _FakeHttpResp(200, self._routes[url])
        return _FakeHttpResp(404, {"error": "not found"})


class TestMmPass4VideoAndArr(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.movies_root = self.root / "movies"
        self.tv_root = self.root / "tv"
        self.staging_root = self.root / "staging"
        self.db_path = self.root / "media_medic.db"
        self.movies_root.mkdir(parents=True)
        self.tv_root.mkdir(parents=True)
        self.staging_root.mkdir(parents=True)

        self.env_patch = patch.dict(
            os.environ,
            {
                "MOVIES_ROOT": str(self.movies_root),
                "TV_ROOT": str(self.tv_root),
                "STAGING_ROOT": str(self.staging_root),
                "MEDIA_MEDIC_DB_PATH": str(self.db_path),
                "ARR_PATH_MAPS": "/movies=/media/movies,/data/media/movies=/media/movies,/tv=/media/tv,/data/media/tv=/media/tv",
                "ARR_WEBHOOK_SECRET": "",
                "ARR_AUTO_REMUX_ON_IMPORT": "false",
                "FOREIGN_DEFAULT_AUDIO": "original",
                "KEEP_LOSSLESS_AUDIO_DEFAULT": "false",
                "RADARR_URL": "http://radarr:7878",
                "RADARR_API_KEY": "test-radarr-key",
                "SONARR_URL": "http://sonarr:8989",
                "SONARR_API_KEY": "test-sonarr-key",
            },
            clear=False,
        )
        self.env_patch.start()
        init_db(self.db_path)

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmp.cleanup()

    def test_language_normalization(self) -> None:
        self.assertEqual(normalize_language_code("Japanese"), "jpn")
        self.assertEqual(normalize_language_code("Korean"), "kor")
        self.assertEqual(normalize_language_code("English"), "eng")
        self.assertEqual(normalize_language_code("fre"), "fra")
        self.assertEqual(normalize_language_code("en-US"), "eng")
        self.assertEqual(normalize_language_code("und"), "und")

    def test_radarr_download_japanese_film_protects_origin_and_keeps_dub_and_srt(self) -> None:
        """Pass 4 Verification Test 1: Japanese film Radarr Download webhook."""
        movie_file = self.movies_root / "Seven Samurai (1954)" / "Seven Samurai (1954).mkv"
        movie_file.parent.mkdir(parents=True)
        movie_file.write_bytes(b"fake-mkv")

        payload = {
            "eventType": "Download",
            "movie": {
                "id": 42,
                "tmdbId": 346,
                "title": "Seven Samurai",
                "originalTitle": "七人の侍",
                "year": 1954,
                "originalLanguage": {"id": 8, "name": "Japanese"},
            },
            "movieFile": {
                "id": 99,
                "path": "/movies/Seven Samurai (1954)/Seven Samurai (1954).mkv",
            },
        }

        res = handle_radarr_webhook(
            payload,
            db_path=self.db_path,
            probe_payload=_make_japanese_film_probe(),
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["origin_lang"], "jpn")
        self.assertEqual(res["origin_confidence"], 1.0)
        self.assertTrue(res["is_foreign_film"])
        self.assertEqual(res["roku_status"], "REMUX_AUDIO_ONLY")
        self.assertIsNone(res["auto_remux_job_id"])  # ARR_AUTO_REMUX_ON_IMPORT=false

        plan = get_video_plan(res["video_file_id"], db_path=self.db_path)
        self.assertIsNotNone(plan)
        assert plan is not None

        # Untouched video copy
        self.assertEqual(plan["after_plan"]["video"][0]["action"], "COPY")
        self.assertEqual(plan["after_plan"]["video"][0]["ffmpeg_video_flag"], "-c:v copy")

        # Must keep Japanese 5.1 (default) + Japanese 2.0 + English Dub 5.1 + English Dub 2.0
        audio_out = plan["after_plan"]["audio"]
        self.assertEqual(len(audio_out), 4)
        self.assertEqual(
            [(a["language"], a["role"], a["target_codec"], a["target_channels"]) for a in audio_out],
            [
                ("jpn", "surround_5_1", "ac3", 6),
                ("jpn", "stereo_2_0", "aac", 2),
                ("eng", "surround_5_1", "ac3", 6),
                ("eng", "stereo_2_0", "aac", 2),
            ],
        )
        # Confirmed Phase 1 preference: Original language is default
        self.assertTrue(audio_out[0]["is_default"])
        self.assertTrue(audio_out[0]["protected_origin"])
        self.assertFalse(audio_out[2]["is_default"])

        # Subtitles: English SRT kept, PGS & French SRT stripped
        subs_out = plan["after_plan"]["subtitles"]
        self.assertEqual(len(subs_out), 1)
        self.assertEqual(subs_out[0]["language"], "eng")
        self.assertEqual(subs_out[0]["codec_name"], "subrip")

        # French dub stripped
        stripped_audio_langs = [
            s["language"] for s in plan["after_plan"]["stripped"] if s["codec_type"] == "audio"
        ]
        self.assertIn("fra", stripped_audio_langs)

        # Optional default_audio="english" override flips default to English dub while preserving Japanese
        eng_default_plan = get_video_plan(
            res["video_file_id"],
            foreign_default_audio="english",
            db_path=self.db_path,
        )
        assert eng_default_plan is not None
        self.assertEqual(eng_default_plan["after_plan"]["audio"][0]["language"], "eng")
        self.assertTrue(eng_default_plan["after_plan"]["audio"][0]["is_default"])
        self.assertTrue(
            any(a["language"] == "jpn" and a["protected_origin"] for a in eng_default_plan["after_plan"]["audio"])
        )

    def test_radarr_download_elf_4k_strips_mjpeg_dubs_pgs_and_warns_bitrate(self) -> None:
        """Pass 4 Verification Test 2: Elf (English) strips foreign dubs/MJPEG/PGS, keeps 4K HDR10 + AC3 5.1 + AAC 2.0 + SRTs."""
        elf_file = self.movies_root / "Elf (2003)" / "Elf (2003) Remux-2160p.mkv"
        elf_file.parent.mkdir(parents=True)
        elf_file.write_bytes(b"fake-elf")

        payload = {
            "eventType": "Download",
            "movie": {
                "id": 7,
                "tmdbId": 10719,
                "title": "Elf",
                "originalTitle": "Elf",
                "year": 2003,
                "originalLanguage": {"id": 1, "name": "English"},
            },
            "movieFile": {
                "id": 77,
                "path": "/data/media/movies/Elf (2003)/Elf (2003) Remux-2160p.mkv",
            },
        }

        res = handle_radarr_webhook(
            payload,
            db_path=self.db_path,
            probe_payload=_make_elf_4k_probe(),
        )
        self.assertEqual(res["origin_lang"], "eng")
        self.assertEqual(res["origin_confidence"], 1.0)
        self.assertFalse(res["is_foreign_film"])
        self.assertEqual(res["roku_status"], "REMUX_AUDIO_ONLY")

        plan = res["plan"]
        # Primary 4K HDR10 video copied untouched
        self.assertEqual(len(plan["after_plan"]["video"]), 1)
        self.assertEqual(plan["after_plan"]["video"][0]["action"], "COPY")
        self.assertEqual(plan["after_plan"]["video"][0]["codec_name"], "hevc")

        # Stream #50 MJPEG cover art stripped
        stripped = plan["after_plan"]["stripped"]
        self.assertTrue(
            any(s["stream_index"] == 50 and s["codec_name"] == "mjpeg" for s in stripped)
        )
        # Foreign dubs & PGS stripped
        self.assertTrue(any(s["codec_type"] == "audio" and s["language"] == "spa" for s in stripped))
        self.assertTrue(any(s["codec_type"] == "audio" and s["language"] == "fra" for s in stripped))
        self.assertTrue(
            any(s["codec_type"] == "subtitle" and s["codec_name"] == "hdmv_pgs_subtitle" for s in stripped)
        )

        # Confirmed Phase 1 preference: lossless DTS-HD MA stripped by default, keeping AC3 5.1 copy + AAC 2.0 downmix
        audio_out = plan["after_plan"]["audio"]
        self.assertEqual(len(audio_out), 2)
        self.assertEqual(audio_out[0]["action"], "COPY")
        self.assertEqual(audio_out[0]["target_codec"], "ac3")
        self.assertEqual(audio_out[0]["target_channels"], 6)
        self.assertTrue(audio_out[0]["is_default"])
        self.assertEqual(audio_out[1]["action"], "DOWNMIX_AAC_2_0")
        self.assertEqual(audio_out[1]["target_codec"], "aac")
        self.assertEqual(audio_out[1]["target_channels"], 2)

        # Optional keep_lossless=True retains DTS-HD MA as track 3
        htpc_plan = get_video_plan(res["video_file_id"], keep_lossless=True, db_path=self.db_path)
        assert htpc_plan is not None
        self.assertEqual(len(htpc_plan["after_plan"]["audio"]), 3)
        self.assertEqual(htpc_plan["after_plan"]["audio"][2]["role"], "lossless_htpc")

        # English SRT + SDH SRT preserved
        subs_out = plan["after_plan"]["subtitles"]
        self.assertEqual(len(subs_out), 2)
        self.assertTrue(all(s["language"] == "eng" and s["codec_name"] == "subrip" for s in subs_out))

        # Non-blocking HIGH_BITRATE_ETHERNET_WARN (> 75 Mbps) emitted
        finding_codes = {f["code"] for f in plan["findings"]}
        self.assertIn("HIGH_BITRATE_ETHERNET_WARN", finding_codes)
        self.assertIn("COVER_ART_VIDEO_STREAM", finding_codes)

    def test_untracked_und_audio_locks_review_required_and_manual_override_unlocks(self) -> None:
        """Pass 4 Verification Test 3: Untracked file with `und` audio tags locks REVIEW_REQUIRED."""
        mystery = self.movies_root / "Mystery Rip (2019)" / "Mystery Rip.mkv"
        mystery.parent.mkdir(parents=True)
        mystery.write_bytes(b"fake-und")

        inspected = inspect_and_upsert_video_file(
            mystery,
            library_type="movie",
            library_root=self.movies_root,
            db_path=self.db_path,
            probe_payload=_make_und_untracked_probe(),
        )
        video = inspected["video"]
        plan = inspected["plan"]

        self.assertEqual(video["roku_status"], "REVIEW_REQUIRED")
        self.assertTrue(video["review_required"])
        self.assertLess(video["origin_confidence"], 0.80)
        self.assertFalse(plan["auto_remux_eligible"])

        # All non-commentary tracks preserved under fail-safe lock
        self.assertEqual(len(plan["after_plan"]["audio"]), 2)
        self.assertTrue(all(a["action"] == "KEEP_PROTECTED" for a in plan["after_plan"]["audio"]))

        # Manual override via PATCH /api/video/{id}/origin unlocks safely
        unlocked = override_video_origin(
            video["id"],
            origin_lang="Korean",
            db_path=self.db_path,
        )
        assert unlocked is not None
        self.assertEqual(unlocked["video"]["origin_lang"], "kor")
        self.assertEqual(unlocked["video"]["origin_confidence"], 1.0)
        self.assertEqual(unlocked["video"]["origin_source"], "user_override")
        self.assertTrue(unlocked["video"]["is_foreign_film"])
        self.assertFalse(unlocked["video"]["review_required"])
        self.assertEqual(unlocked["video"]["roku_status"], "REMUX_AUDIO_ONLY")

    def test_sonarr_webhook_auto_remux_enqueue_and_never_auto_transcodes_video(self) -> None:
        ep_file = self.tv_root / "Shogun" / "Season 01" / "Shogun - S01E01.mkv"
        ep_file.parent.mkdir(parents=True)
        ep_file.write_bytes(b"fake-ep")

        vc1_file = self.movies_root / "Old BluRay (2007)" / "Old BluRay.mkv"
        vc1_file.parent.mkdir(parents=True)
        vc1_file.write_bytes(b"fake-vc1")

        with patch.dict(os.environ, {"ARR_AUTO_REMUX_ON_IMPORT": "true"}):
            # 1. Sonarr Test event
            test_res = handle_sonarr_webhook({"eventType": "Test"}, db_path=self.db_path)
            self.assertTrue(test_res["ok"])
            self.assertEqual(test_res["action_taken"], "test_ok")

            # 2. Sonarr Download (REMUX_AUDIO_ONLY + confidence 1.0 -> auto-enqueues job)
            dl_res = handle_sonarr_webhook(
                {
                    "eventType": "Download",
                    "series": {
                        "id": 15,
                        "tvdbId": 392256,
                        "title": "Shogun",
                        "year": 2024,
                        "originalLanguage": {"name": "Japanese"},
                    },
                    "episodes": [{"seasonNumber": 1, "episodeNumber": 1, "title": "Anjin"}],
                    "episodeFile": {
                        "id": 501,
                        "path": "/data/media/tv/Shogun/Season 01/Shogun - S01E01.mkv",
                    },
                },
                db_path=self.db_path,
                probe_payload=_make_japanese_film_probe(),
            )
            self.assertEqual(dl_res["origin_lang"], "jpn")
            self.assertEqual(dl_res["roku_status"], "REMUX_AUDIO_ONLY")
            self.assertIsNotNone(dl_res["auto_remux_job_id"])

            # 3. Radarr Download with VC-1 (VIDEO_TRANSCODE_NEEDED -> NEVER auto-enqueued!)
            vc1_res = handle_radarr_webhook(
                {
                    "eventType": "Download",
                    "movie": {
                        "id": 88,
                        "tmdbId": 1001,
                        "title": "Old BluRay",
                        "year": 2007,
                        "originalLanguage": {"name": "English"},
                    },
                    "movieFile": {
                        "id": 880,
                        "path": "/movies/Old BluRay (2007)/Old BluRay.mkv",
                    },
                },
                db_path=self.db_path,
                probe_payload=_make_vc1_incompatible_probe(),
            )
            self.assertEqual(vc1_res["roku_status"], "VIDEO_TRANSCODE_NEEDED")
            self.assertIsNone(vc1_res["auto_remux_job_id"])

        events = list_arr_events(db_path=self.db_path)
        self.assertGreaterEqual(events["total"], 3)

    def test_full_arr_sync_and_scanner_cache_and_skip_rules(self) -> None:
        # Create valid movie, staging file, _orig backup, AppleDouble ._*, and sibling .nfo
        movie_ok = self.movies_root / "Parasite (2019)" / "Parasite (2019).mkv"
        movie_ok.parent.mkdir(parents=True)
        movie_ok.write_bytes(b"parasite-bytes")
        (movie_ok.parent / "._Parasite (2019).mkv").write_bytes(b"appledouble")
        (movie_ok.parent / "Parasite (2019)_orig.mkv").write_bytes(b"backup")
        (self.staging_root / "temp_remux.mkv").write_bytes(b"staging")

        ep_ok = self.tv_root / "Dark" / "Season 01" / "Dark - S01E01.mkv"
        ep_ok.parent.mkdir(parents=True)
        ep_ok.write_bytes(b"dark-bytes")

        probe_calls = {"count": 0}

        def fake_probe(_path: Path) -> dict[str, Any]:
            probe_calls["count"] += 1
            return _make_japanese_film_probe()

        # First scan probes both valid files and skips ._* / _orig / staging
        scan1 = scan_video_libraries(db_path=self.db_path, probe_fn=fake_probe)
        self.assertEqual(scan1["total_scanned"], 2)
        self.assertEqual(scan1["probed_fresh"], 2)
        self.assertEqual(scan1["cache_hits"], 0)
        self.assertEqual(probe_calls["count"], 2)

        # Second scan hits mtime_ns + size_bytes cache (zero extra ffprobe calls!)
        scan2 = scan_video_libraries(db_path=self.db_path, probe_fn=fake_probe)
        self.assertEqual(scan2["total_scanned"], 2)
        self.assertEqual(scan2["probed_fresh"], 0)
        self.assertEqual(scan2["cache_hits"], 2)
        self.assertEqual(probe_calls["count"], 2)

        # Full local Arr API sync merges Korean (Radarr) and German (Sonarr)
        fake_http = _FakeArrHttpClient(
            {
                "http://radarr:7878/api/v3/movie": [
                    {
                        "id": 101,
                        "tmdbId": 496243,
                        "title": "Parasite",
                        "originalTitle": "기생충",
                        "year": 2019,
                        "originalLanguage": {"name": "Korean"},
                        "movieFile": {
                            "path": "/movies/Parasite (2019)/Parasite (2019).mkv"
                        },
                    }
                ],
                "http://sonarr:8989/api/v3/series": [
                    {
                        "id": 202,
                        "tvdbId": 334824,
                        "title": "Dark",
                        "year": 2017,
                        "originalLanguage": {"name": "German"},
                    }
                ],
                "http://sonarr:8989/api/v3/episodefile?seriesId=202": [
                    {
                        "id": 303,
                        "path": "/tv/Dark/Season 01/Dark - S01E01.mkv",
                    }
                ],
            }
        )
        sync_res = sync_arr_libraries(db_path=self.db_path, http_client=fake_http)
        self.assertTrue(sync_res["radarr"]["reachable"])
        self.assertEqual(sync_res["radarr"]["synced_movies"], 1)
        self.assertTrue(sync_res["sonarr"]["reachable"])
        self.assertEqual(sync_res["sonarr"]["synced_episodes"], 1)

        lib_foreign = list_video_library(foreign=True, db_path=self.db_path)
        self.assertEqual(lib_foreign["total"], 2)
        langs = {item["origin_lang"] for item in lib_foreign["items"]}
        self.assertEqual(langs, {"kor", "deu"})

    def test_nfo_fallback_path_confinement_webhook_secret_and_disk_preflight(self) -> None:
        # 1. Local .nfo fallback yields confidence 0.95
        nfo_movie = self.movies_root / "Amelie (2001)" / "Amelie (2001).mkv"
        nfo_movie.parent.mkdir(parents=True)
        nfo_movie.write_bytes(b"fake")
        (nfo_movie.parent / "Amelie (2001).nfo").write_text(
            "<movie><title>Amelie</title><country>France</country><tmdbid>194</tmdbid></movie>",
            encoding="utf-8",
        )
        nfo = read_nfo_metadata(nfo_movie)
        self.assertIsNotNone(nfo)
        assert nfo is not None
        self.assertEqual(nfo.origin_lang, "fra")
        origin = classify_video_origin(file_path=nfo_movie, audio_streams=[], nfo_metadata=nfo)
        self.assertEqual(origin.origin_lang, "fra")
        self.assertEqual(origin.origin_confidence, 0.95)
        self.assertEqual(origin.origin_source, "nfo")

        # 2. Path traversal outside library root is strictly rejected
        with self.assertRaises(ValueError):
            map_arr_path("/movies/../../etc/passwd", library_type="movie", settings=get_settings())

        # 3. Optional webhook secret enforcement
        with patch.dict(os.environ, {"ARR_WEBHOOK_SECRET": "super-local-secret"}):
            with self.assertRaises(PermissionError):
                verify_webhook_secret({"X-MM-Webhook-Secret": "wrong"}, settings=get_settings())
            self.assertTrue(
                verify_webhook_secret({"X-MM-Webhook-Secret": "super-local-secret"}, settings=get_settings())
            )

        # 4. Disk-space preflight switches to staging swap when source exceeds target drive free space
        huge_preflight = compute_disk_preflight(
            nfo_movie,
            size_bytes=100 * 1024**4,  # 100 TB forces staging swap check
            settings=get_settings(),
        )
        self.assertTrue(huge_preflight["use_staging_swap"])
        self.assertEqual(huge_preflight["multiplier"], 1.15)


if __name__ == "__main__":
    unittest.main()
