from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any, Optional

from backend.db import db_write_session, init_db
from backend.disc_normalizer import (
    build_disc_normalization_preview,
    canonical_disc_folder_name,
    infer_disc_and_track_from_filename,
    resolve_unified_year,
)
from backend.folder_classifier import FolderRole
from backend.music_auditor import (
    dismiss_music_audit_finding,
    is_joint_collaboration,
    list_music_audit_findings,
    normalize_artist_alnum,
    normalize_display_artist,
    reopen_music_audit_finding,
    run_music_audit,
)
from backend.music_sovereignty import scan_music_sovereignty

try:
    from fastapi.testclient import TestClient
    from backend.main import app as fastapi_app
except Exception:  # pragma: no cover - optional if httpx not installed
    TestClient = None  # type: ignore[assignment]
    fastapi_app = None  # type: ignore[assignment]


def _seed_folder(
    conn,
    *,
    rel_path: str,
    abs_path: str,
    role: str = FolderRole.ALBUM_ROOT.value,
    parent_rel_path: Optional[str] = None,
    cluster_root_rel_path: Optional[str] = None,
    parsed_artist: Optional[str] = None,
    parsed_album: Optional[str] = None,
    parsed_year: Optional[int] = None,
    catalog_id: Optional[str] = None,
    disc_no: Optional[int] = None,
    appledouble_files: Optional[list[str]] = None,
) -> int:
    folder_name = Path(rel_path).name if rel_path != "." else "music"
    cur = conn.execute(
        """
        INSERT INTO music_folders (
            rel_path, abs_path, parent_rel_path, folder_name, role,
            cluster_root_rel_path, parsed_artist, parsed_album, parsed_year,
            catalog_id, disc_no, appledouble_files_json, scanned_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '2026-01-01T00:00:00Z')
        """,
        (
            rel_path,
            abs_path,
            parent_rel_path,
            folder_name,
            role,
            cluster_root_rel_path or rel_path,
            parsed_artist,
            parsed_album,
            parsed_year,
            catalog_id,
            disc_no,
            json.dumps(appledouble_files or []),
        ),
    )
    return int(cur.lastrowid)


def _seed_track(
    conn,
    *,
    folder_id: int,
    cluster_root_rel_path: str,
    rel_path: str,
    abs_path: str,
    artist: Optional[str] = None,
    album_artist: Optional[str] = None,
    album: Optional[str] = None,
    title: Optional[str] = None,
    track_no: Optional[int] = None,
    disc_no: Optional[int] = None,
    year: Optional[int] = None,
    bitrate: Optional[int] = 320000,
    header_error: Optional[str] = None,
) -> int:
    fname = Path(abs_path).name
    ext = Path(abs_path).suffix.lstrip(".").lower() or "mp3"
    cur = conn.execute(
        """
        INSERT INTO music_tracks (
            folder_id, cluster_root_rel_path, path, rel_path, filename, format,
            artist, album_artist, album, title, track_no, disc_no, year,
            bitrate, header_error, mtime, file_size, scanned_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1700000000.0, 4096, '2026-01-01T00:00:00Z')
        """,
        (
            folder_id,
            cluster_root_rel_path,
            abs_path,
            rel_path,
            fname,
            ext,
            artist,
            album_artist,
            album,
            title,
            track_no,
            disc_no,
            year,
            bitrate,
            header_error,
        ),
    )
    return int(cur.lastrowid)


class TestMmPass2DiscNormalizer(unittest.TestCase):
    def test_canonical_disc_folder_name_and_filename_inference(self) -> None:
        cases = [
            ("CD 1", ("Disc 1", 1)),
            ("CD01", ("Disc 1", 1)),
            ("Disk 2", ("Disc 2", 2)),
            ("Disc 03", ("Disc 3", 3)),
            ("CD 3 (Bonus)", ("Disc 3", 3)),
            ("Plate A", ("Disc 1", 1)),
            ("Side A", ("Disc 1", 1)),
            ("Side B", ("Disc 2", 2)),
            ("Volume 4", ("Disc 4", 4)),
            ("Vol. 2", ("Disc 2", 2)),
        ]
        for raw, expected in cases:
            self.assertEqual(canonical_disc_folder_name(raw), expected, msg=f"Failed on {raw}")

        self.assertIsNone(canonical_disc_folder_name("Bonus Artwork"))
        self.assertEqual(infer_disc_and_track_from_filename("1-01 Intro.flac"), (1, 1))
        self.assertEqual(infer_disc_and_track_from_filename("2-14 Finale.mp3"), (2, 14))
        self.assertEqual(infer_disc_and_track_from_filename("03 - Solo Track.flac"), (None, 3))

    def test_zero_overwrite_collision_guard_and_canonical_renames(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "mm.db"
            init_db(db_path)
            root = Path(tmp) / "music"

            # Box set 1: Clean legacy renames (CD 1 -> Disc 1, Disk 2 -> Disc 2, CD 3 (Bonus) -> Disc 3)
            box1_rel = "Bill Evans/Complete Riverside"
            box1_abs = root / "Bill Evans" / "Complete Riverside"
            # Box set 2: Collision where Disc 1 already exists alongside CD 1
            box2_rel = "Miles Davis/Complete Plugged Nickel"
            box2_abs = root / "Miles Davis" / "Complete Plugged Nickel"

            with db_write_session(db_path) as conn:
                _seed_folder(
                    conn,
                    rel_path=box1_rel,
                    abs_path=box1_abs.as_posix(),
                    role=FolderRole.BOX_SET_ROOT.value,
                    parent_rel_path="Bill Evans",
                    parsed_artist="Bill Evans",
                    parsed_album="Complete Riverside",
                    parsed_year=1984,
                )
                for sub, d_no, track_yr in [
                    ("CD 1", 1, 1956),
                    ("Disk 2", 2, 1958),
                    ("CD 3 (Bonus)", 3, 1961),
                ]:
                    sub_rel = f"{box1_rel}/{sub}"
                    sub_abs = box1_abs / sub
                    fid = _seed_folder(
                        conn,
                        rel_path=sub_rel,
                        abs_path=sub_abs.as_posix(),
                        role=FolderRole.DISC_SUBFOLDER.value,
                        parent_rel_path=box1_rel,
                        cluster_root_rel_path=box1_rel,
                        disc_no=d_no,
                    )
                    _seed_track(
                        conn,
                        folder_id=fid,
                        cluster_root_rel_path=box1_rel,
                        rel_path=f"{sub_rel}/01 Track.flac",
                        abs_path=(sub_abs / "01 Track.flac").as_posix(),
                        artist="Bill Evans",
                        album_artist="Bill Evans",
                        album="Complete Riverside",
                        title="Track",
                        track_no=1,
                        disc_no=None,  # inferred from parent subfolder
                        year=track_yr,
                    )

                # Collision box set: both "Disc 1" and "CD 1" exist
                _seed_folder(
                    conn,
                    rel_path=box2_rel,
                    abs_path=box2_abs.as_posix(),
                    role=FolderRole.BOX_SET_ROOT.value,
                    parent_rel_path="Miles Davis",
                    parsed_artist="Miles Davis",
                    parsed_album="Complete Plugged Nickel",
                )
                f_existing = _seed_folder(
                    conn,
                    rel_path=f"{box2_rel}/Disc 1",
                    abs_path=(box2_abs / "Disc 1").as_posix(),
                    role=FolderRole.DISC_SUBFOLDER.value,
                    parent_rel_path=box2_rel,
                    cluster_root_rel_path=box2_rel,
                    disc_no=1,
                )
                f_colliding = _seed_folder(
                    conn,
                    rel_path=f"{box2_rel}/CD 1",
                    abs_path=(box2_abs / "CD 1").as_posix(),
                    role=FolderRole.DISC_SUBFOLDER.value,
                    parent_rel_path=box2_rel,
                    cluster_root_rel_path=box2_rel,
                    disc_no=1,
                )
                _seed_track(
                    conn,
                    folder_id=f_existing,
                    cluster_root_rel_path=box2_rel,
                    rel_path=f"{box2_rel}/Disc 1/01 Walkin.flac",
                    abs_path=(box2_abs / "Disc 1" / "01 Walkin.flac").as_posix(),
                    artist="Miles Davis",
                    album_artist="Miles Davis",
                    album="Complete Plugged Nickel",
                    title="Walkin",
                    track_no=1,
                    disc_no=1,
                    year=1965,
                )
                _seed_track(
                    conn,
                    folder_id=f_colliding,
                    cluster_root_rel_path=box2_rel,
                    rel_path=f"{box2_rel}/CD 1/01 Walkin Alt.flac",
                    abs_path=(box2_abs / "CD 1" / "01 Walkin Alt.flac").as_posix(),
                    artist="Miles Davis",
                    album_artist="Miles Davis",
                    album="Complete Plugged Nickel",
                    title="Walkin Alt",
                    track_no=1,
                    disc_no=1,
                    year=1965,
                )

            preview = build_disc_normalization_preview(
                db_path=db_path,
                mode="TAG_ONLY",
                only_actionable=True,
                check_filesystem=False,
            )
            by_rel = {item["cluster_rel_path"]: item for item in preview["items"]}

            # Verify Box 1 canonical renames + year unification (folder parsed_year=1984 wins)
            b1 = by_rel[box1_rel]
            self.assertEqual(b1["disc_total"], 3)
            self.assertEqual(b1["unified_year"], 1984)
            self.assertEqual(b1["year_source"], "folder_sovereignty")
            self.assertEqual(b1["distinct_years_found"], [1956, 1958, 1961])
            renames = {r["current_name"]: r for r in b1["subfolder_renames"]}
            self.assertEqual(renames["CD 1"]["canonical_name"], "Disc 1")
            self.assertEqual(renames["CD 1"]["status"], "READY")
            self.assertEqual(renames["Disk 2"]["canonical_name"], "Disc 2")
            self.assertEqual(renames["CD 3 (Bonus)"]["canonical_name"], "Disc 3")
            # Missing disc_no inferred from parent subfolder
            self.assertEqual(
                sorted(op["proposed_disc_no"] for op in b1["track_ops"]),
                [1, 2, 3],
            )

            # Verify Box 2 zero-overwrite COLLISION + duplicate (disc_no=1, track_no=1) detection
            b2 = by_rel[box2_rel]
            self.assertGreaterEqual(len(b2["collisions"]), 1)
            self.assertEqual(b2["subfolder_renames"][0]["status"], "COLLISION")
            self.assertIn("COLLISION", b2["subfolder_renames"][0]["warning"])
            self.assertEqual(len(b2["duplicate_pairs"]), 1)
            self.assertEqual(b2["duplicate_pairs"][0]["disc_no"], 1)
            self.assertEqual(b2["duplicate_pairs"][0]["track_no"], 1)

    def test_flat_multi_disc_dual_mode_and_modal_year_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "mm.db"
            init_db(db_path)
            root = Path(tmp) / "music"
            flat_rel = "Pink Floyd/The Wall"
            flat_abs = root / "Pink Floyd" / "The Wall"

            with db_write_session(db_path) as conn:
                fid = _seed_folder(
                    conn,
                    rel_path=flat_rel,
                    abs_path=flat_abs.as_posix(),
                    role=FolderRole.ALBUM_ROOT.value,
                    parent_rel_path="Pink Floyd",
                    parsed_artist="Pink Floyd",
                    parsed_album="The Wall",
                    parsed_year=None,  # test modal year fallback
                )
                for fname, yr in [
                    ("1-01 In the Flesh.flac", 1979),
                    ("1-02 The Thin Ice.flac", 1979),
                    ("2-01 Hey You.flac", 1994),
                ]:
                    _seed_track(
                        conn,
                        folder_id=fid,
                        cluster_root_rel_path=flat_rel,
                        rel_path=f"{flat_rel}/{fname}",
                        abs_path=(flat_abs / fname).as_posix(),
                        artist="Pink Floyd",
                        album_artist="Pink Floyd",
                        album="The Wall",
                        title=fname,
                        track_no=None,
                        disc_no=None,
                        year=yr,
                    )

            # Mode 1: TAG_ONLY (default) — zero file moves
            tag_only = build_disc_normalization_preview(
                db_path=db_path, mode="TAG_ONLY", check_filesystem=False
            )
            self.assertFalse(tag_only["summary"]["relocate_files"])
            item_tag = tag_only["items"][0]
            self.assertTrue(item_tag["is_flat_multi_disc"])
            self.assertEqual(item_tag["disc_total"], 2)
            self.assertEqual(item_tag["unified_year"], 1979)
            self.assertEqual(item_tag["year_source"], "modal_track_year")
            self.assertTrue(all(not op["move_required"] for op in item_tag["track_ops"]))
            self.assertTrue(
                all(op["current_path"] == op["proposed_path"] for op in item_tag["track_ops"])
            )

            # Mode 2: MATERIALIZE_DISCS (opt-in) — proposes Disc 1/ and Disc 2/ moves
            mat = build_disc_normalization_preview(
                db_path=db_path, mode="MATERIALIZE_DISCS", check_filesystem=False
            )
            self.assertTrue(mat["summary"]["relocate_files"])
            item_mat = mat["items"][0]
            self.assertTrue(all(op["move_required"] for op in item_mat["track_ops"]))
            proposed_paths = {op["filename"]: op["proposed_path"] for op in item_mat["track_ops"]}
            self.assertTrue(proposed_paths["1-01 In the Flesh.flac"].endswith("/Disc 1/1-01 In the Flesh.flac"))
            self.assertTrue(proposed_paths["2-01 Hey You.flac"].endswith("/Disc 2/2-01 Hey You.flac"))

        # Direct unit check on resolve_unified_year tie-breaker
        self.assertEqual(resolve_unified_year(None, [1982, 1980, 1982, 1980])[0], 1980)


class TestMmPass2MusicAnomalyAuditor(unittest.TestCase):
    def test_helper_normalizers_and_joint_collaborations(self) -> None:
        self.assertEqual(normalize_artist_alnum("Q Project"), normalize_artist_alnum("Q.-Project"))
        self.assertEqual(normalize_display_artist("MAKOTO"), "Makoto")
        self.assertEqual(normalize_display_artist("PFM"), "PFM")
        self.assertEqual(normalize_display_artist("DJ DB"), "DJ DB")
        self.assertTrue(is_joint_collaboration("Bukem & The Peshay", ["Bukem", "The Peshay"]))
        self.assertFalse(is_joint_collaboration("Odyssey", ["Blame", "Justice"]))

    def test_live_anomaly_fixture_db_all_8_detectors_and_sub_second_speed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "mm_audit.db"
            init_db(db_path)
            root = Path(tmp) / "music"
            root.mkdir()

            # Create real on-disk suspect files for M4A-as-MP3 and corrupt MPEG probe
            suspect_dir = root / "Suspect Audio" / "Broken EP"
            suspect_dir.mkdir(parents=True)
            m4a_as_mp3 = suspect_dir / "01 Disguised.mp3"
            m4a_as_mp3.write_bytes(b"\x00\x00\x00\x18ftypM4A \x00\x00\x00\x00M4A isommp42")
            corrupt_mp3 = suspect_dir / "02 Corrupt.mp3"
            corrupt_mp3.write_bytes(b"NOT_AN_MPEG_FRAME_JUST_GARBAGE_BYTES_0123456789")

            with db_write_session(db_path) as conn:
                # 1 & 2: Ils / 360° Clic / Overhead Projections / Night Train / Chord Data (AA=Odyssey)
                rel_split = "Blame/Ils - 360° Clic - Overhead Projections - Night Train - Chord Data"
                fid = _seed_folder(
                    conn,
                    rel_path=rel_split,
                    abs_path=(root / rel_split).as_posix(),
                    parent_rel_path="Blame",
                    parsed_artist="Blame",
                    parsed_album="360° Clic",
                )
                _seed_track(
                    conn,
                    folder_id=fid,
                    cluster_root_rel_path=rel_split,
                    rel_path=f"{rel_split}/01 360 Clic.mp3",
                    abs_path=(root / rel_split / "01 360 Clic.mp3").as_posix(),
                    artist="Blame",
                    album_artist="Odyssey",
                    album="Ils / 360° Clic / Overhead Projections / Night Train / Chord Data",
                    title="360° Clic",
                    track_no=1,
                )

                # GLR019 with AA=DJ DB (solo artist PFM)
                rel_glr19 = "PFM/(GLR019) One & Only"
                fid = _seed_folder(
                    conn,
                    rel_path=rel_glr19,
                    abs_path=(root / rel_glr19).as_posix(),
                    parent_rel_path="PFM",
                    parsed_artist="PFM",
                    parsed_album="One & Only",
                    catalog_id="GLR019",
                )
                _seed_track(
                    conn,
                    folder_id=fid,
                    cluster_root_rel_path=rel_glr19,
                    rel_path=f"{rel_glr19}/01 One & Only.flac",
                    abs_path=(root / rel_glr19 / "01 One & Only.flac").as_posix(),
                    artist="PFM",
                    album_artist="DJ DB",
                    album="One & Only",
                    title="One & Only",
                )

                # [GLRMA004] with AA=Source Direct (solo artist MAKOTO — tests ALL-CAPS -> Makoto)
                rel_glrma = "Makoto/[GLRMA004] Far East"
                fid = _seed_folder(
                    conn,
                    rel_path=rel_glrma,
                    abs_path=(root / rel_glrma).as_posix(),
                    parent_rel_path="Makoto",
                    parsed_artist="Makoto",
                    parsed_album="Far East",
                    catalog_id="GLRMA004",
                )
                _seed_track(
                    conn,
                    folder_id=fid,
                    cluster_root_rel_path=rel_glrma,
                    rel_path=f"{rel_glrma}/01 Far East.mp3",
                    abs_path=(root / rel_glrma / "01 Far East.mp3").as_posix(),
                    artist="MAKOTO",
                    album_artist="Source Direct",
                    album="Far East",
                    title="Far East",
                )

                # Detector 3: CATALOG_OR_DATE_IN_AA: (GLR035), Nu Moon – Dark Matter, Santana - Abraxas - DVD-A
                for rel_p, art, aa, alb, cat in [
                    ("Artemis/(GLR035) Elysian Fields", "Artemis", "(GLR035)", "Elysian Fields", "GLR035"),
                    ("Nu Moon/Dark Matter", "Nu Moon", "Nu Moon \u2013 Dark Matter", "Dark Matter", None),
                    ("Santana/Abraxas", "Santana", "Santana - Abraxas - DVD-A", "Abraxas", None),
                ]:
                    fid = _seed_folder(
                        conn,
                        rel_path=rel_p,
                        abs_path=(root / rel_p).as_posix(),
                        parent_rel_path=art,
                        parsed_artist=art,
                        parsed_album=alb,
                        catalog_id=cat,
                    )
                    _seed_track(
                        conn,
                        folder_id=fid,
                        cluster_root_rel_path=rel_p,
                        rel_path=f"{rel_p}/01 Track.flac",
                        abs_path=(root / rel_p / "01 Track.flac").as_posix(),
                        artist=art,
                        album_artist=aa,
                        album=alb,
                        title="Track",
                    )

                # Alphanumeric punctuation false-positive guard: Q Project vs Q.-Project -> ZERO finding
                rel_q = "Q Project/Champion Sound"
                fid = _seed_folder(
                    conn,
                    rel_path=rel_q,
                    abs_path=(root / rel_q).as_posix(),
                    parent_rel_path="Q Project",
                    parsed_artist="Q Project",
                    parsed_album="Champion Sound",
                )
                _seed_track(
                    conn,
                    folder_id=fid,
                    cluster_root_rel_path=rel_q,
                    rel_path=f"{rel_q}/01 Champion Sound.flac",
                    abs_path=(root / rel_q / "01 Champion Sound.flac").as_posix(),
                    artist="Q Project",
                    album_artist="Q.-Project",
                    album="Champion Sound",
                    title="Champion Sound",
                )

                # Detector 4: MULTI_ARTIST_NON_VA_SPLIT (triggers) vs Joint Collab (preserved)
                rel_split_va = "Good Looking/Earth Vol 1"
                fid = _seed_folder(
                    conn,
                    rel_path=rel_split_va,
                    abs_path=(root / rel_split_va).as_posix(),
                    parent_rel_path="Good Looking",
                    parsed_artist="Good Looking",
                    parsed_album="Earth Vol 1",
                )
                _seed_track(
                    conn,
                    folder_id=fid,
                    cluster_root_rel_path=rel_split_va,
                    rel_path=f"{rel_split_va}/01 A.flac",
                    abs_path=(root / rel_split_va / "01 A.flac").as_posix(),
                    artist="Blame",
                    album_artist="LTJ Bukem",
                    album="Earth Vol 1",
                    title="A",
                )
                _seed_track(
                    conn,
                    folder_id=fid,
                    cluster_root_rel_path=rel_split_va,
                    rel_path=f"{rel_split_va}/02 B.flac",
                    abs_path=(root / rel_split_va / "02 B.flac").as_posix(),
                    artist="PFM",
                    album_artist="LTJ Bukem",
                    album="Earth Vol 1",
                    title="B",
                )

                # True Joint Collaboration: Bukem & The Peshay -> preserved (no finding)
                rel_joint = "Bukem & The Peshay/19.5"
                fid = _seed_folder(
                    conn,
                    rel_path=rel_joint,
                    abs_path=(root / rel_joint).as_posix(),
                    parent_rel_path="Bukem & The Peshay",
                    parsed_artist="Bukem & The Peshay",
                    parsed_album="19.5",
                )
                _seed_track(
                    conn,
                    folder_id=fid,
                    cluster_root_rel_path=rel_joint,
                    rel_path=f"{rel_joint}/01 19.5.flac",
                    abs_path=(root / rel_joint / "01 19.5.flac").as_posix(),
                    artist="Bukem",
                    album_artist="Bukem & The Peshay",
                    album="19.5",
                    title="19.5",
                )
                _seed_track(
                    conn,
                    folder_id=fid,
                    cluster_root_rel_path=rel_joint,
                    rel_path=f"{rel_joint}/02 Reprise.flac",
                    abs_path=(root / rel_joint / "02 Reprise.flac").as_posix(),
                    artist="The Peshay",
                    album_artist="Bukem & The Peshay",
                    album="19.5",
                    title="Reprise",
                )

                # Detector 5: SHATTERED_BOX_SET (Bill Evans + Bill Evans Trio, Disc 1 & Disc 2)
                for parent, rel_p, d_no, fname in [
                    ("Bill Evans", "Bill Evans/Complete Village Vanguard", 1, "1-01 Gloria's Step.flac"),
                    ("Bill Evans Trio", "Bill Evans Trio/Complete Village Vanguard", 2, "2-01 Solar.flac"),
                ]:
                    fid = _seed_folder(
                        conn,
                        rel_path=rel_p,
                        abs_path=(root / rel_p).as_posix(),
                        parent_rel_path=parent,
                        parsed_artist=parent,
                        parsed_album="Complete Village Vanguard",
                    )
                    _seed_track(
                        conn,
                        folder_id=fid,
                        cluster_root_rel_path=rel_p,
                        rel_path=f"{rel_p}/{fname}",
                        abs_path=(root / rel_p / fname).as_posix(),
                        artist=parent,
                        album_artist=parent,
                        album="Complete Village Vanguard",
                        title=fname,
                        disc_no=d_no,
                    )

                # Detector 6: CROSS_FOLDER_ALBUM_SPLIT (Various Artists/Connectivity! (disc 1) + Mahogany/Connectivity!)
                for parent, rel_p, aa, alb in [
                    ("Various Artists", "Various Artists/Connectivity! (disc 1)", "Various Artists", "Connectivity!"),
                    ("Mahogany", "Mahogany/Connectivity!", "Mahogany", "Connectivity!"),
                ]:
                    fid = _seed_folder(
                        conn,
                        rel_path=rel_p,
                        abs_path=(root / rel_p).as_posix(),
                        parent_rel_path=parent,
                        parsed_artist=parent,
                        parsed_album="Connectivity!",
                    )
                    _seed_track(
                        conn,
                        folder_id=fid,
                        cluster_root_rel_path=rel_p,
                        rel_path=f"{rel_p}/01 Track.flac",
                        abs_path=(root / rel_p / "01 Track.flac").as_posix(),
                        artist="Mahogany" if parent == "Mahogany" else "Artist A",
                        album_artist=aa,
                        album=alb,
                        title="Track",
                    )

                # Detector 7: APPLEDOUBLE_OR_CORRUPT (._33bpm.mp3 + M4A-as-MP3 + Corrupt MPEG)
                rel_ad = "Suspect Audio/Broken EP"
                fid_ad = _seed_folder(
                    conn,
                    rel_path=rel_ad,
                    abs_path=suspect_dir.as_posix(),
                    parent_rel_path="Suspect Audio",
                    parsed_artist="Suspect Audio",
                    parsed_album="Broken EP",
                    appledouble_files=["._33bpm.mp3"],
                )
                # Suspect tracks with bitrate=None and missing tags trigger targeted probe_audio_header
                _seed_track(
                    conn,
                    folder_id=fid_ad,
                    cluster_root_rel_path=rel_ad,
                    rel_path=f"{rel_ad}/01 Disguised.mp3",
                    abs_path=m4a_as_mp3.as_posix(),
                    artist=None,
                    album_artist=None,
                    album=None,
                    title=None,
                    bitrate=None,
                )
                _seed_track(
                    conn,
                    folder_id=fid_ad,
                    cluster_root_rel_path=rel_ad,
                    rel_path=f"{rel_ad}/02 Corrupt.mp3",
                    abs_path=corrupt_mp3.as_posix(),
                    artist=None,
                    album_artist=None,
                    album=None,
                    title=None,
                    bitrate=None,
                )

                # Detector 8: FOLDER_VS_TAG_DRIFT (Ask Me No Questions vs John Peel's Dandelion Singles Collection)
                rel_drift = "Bridget St John/Ask Me No Questions"
                fid = _seed_folder(
                    conn,
                    rel_path=rel_drift,
                    abs_path=(root / rel_drift).as_posix(),
                    parent_rel_path="Bridget St John",
                    parsed_artist="Bridget St John",
                    parsed_album="Ask Me No Questions",
                    parsed_year=1969,
                )
                _seed_track(
                    conn,
                    folder_id=fid,
                    cluster_root_rel_path=rel_drift,
                    rel_path=f"{rel_drift}/01 To B Without A Hitch.flac",
                    abs_path=(root / rel_drift / "01 To B Without A Hitch.flac").as_posix(),
                    artist="Bridget St John",
                    album_artist="Bridget St John",
                    album="John Peel's Dandelion Singles Collection",
                    title="To B Without A Hitch",
                    year=1999,
                )

                # Legitimate single-track VA compilation for dismissal test: URGH! A Music War
                rel_urgh = "Various Artists/URGH! A Music War"
                fid = _seed_folder(
                    conn,
                    rel_path=rel_urgh,
                    abs_path=(root / rel_urgh).as_posix(),
                    parent_rel_path="Various Artists",
                    parsed_artist="Various Artists",
                    parsed_album="URGH! A Music War",
                )
                _seed_track(
                    conn,
                    folder_id=fid,
                    cluster_root_rel_path=rel_urgh,
                    rel_path=f"{rel_urgh}/01 Driven To Tears.mp3",
                    abs_path=(root / rel_urgh / "01 Driven To Tears.mp3").as_posix(),
                    artist="The Police",
                    album_artist="Various Artists",
                    album="URGH! A Music War",
                    title="Driven To Tears",
                )

            # Run the auditor and verify sub-second execution + all 8 detector codes
            run_summary = run_music_audit(db_path=db_path)
            self.assertEqual(run_summary["status"], "completed")
            self.assertLess(run_summary["elapsed_ms"], 1000.0)

            for code in (
                "SINGLE_ARTIST_AA_MISMATCH",
                "SPLIT_SINGLE_MISATTRIBUTION",
                "CATALOG_OR_DATE_IN_AA",
                "MULTI_ARTIST_NON_VA_SPLIT",
                "SHATTERED_BOX_SET",
                "CROSS_FOLDER_ALBUM_SPLIT",
                "APPLEDOUBLE_OR_CORRUPT",
                "FOLDER_VS_TAG_DRIFT",
            ):
                self.assertGreaterEqual(
                    run_summary["by_code"][code],
                    1,
                    msg=f"Expected >= 1 finding for detector {code}",
                )

            all_open = list_music_audit_findings(db_path=db_path, status="open", page_size=200)["items"]

            # Verify Ils/360° Clic split single trimmed to owned track title + strips MusicBrainz IDs
            split_items = [
                f for f in all_open
                if f["detector_code"] == "SPLIT_SINGLE_MISATTRIBUTION"
                and f["folder_rel_path"] == rel_split
            ]
            self.assertEqual(len(split_items), 1)
            self.assertEqual(split_items[0]["severity"], "HIGH")
            self.assertEqual(split_items[0]["proposed_diff"]["album_artist"]["to"], "Blame")
            self.assertEqual(split_items[0]["proposed_diff"]["album"]["to"], "360° Clic")
            self.assertIn("MUSICBRAINZ_ALBUMID", split_items[0]["proposed_diff"]["strip_tags"])
            self.assertIn("MUSICBRAINZ_ALBUMARTISTID", split_items[0]["proposed_diff"]["strip_tags"])

            # Verify MAKOTO ALL-CAPS title-cased to Makoto
            makoto_items = [
                f for f in all_open
                if f["detector_code"] == "SINGLE_ARTIST_AA_MISMATCH"
                and f["folder_rel_path"] == rel_glrma
            ]
            self.assertEqual(len(makoto_items), 1)
            self.assertEqual(makoto_items[0]["proposed_diff"]["album_artist"]["to"], "Makoto")

            # Verify Q Project vs Q.-Project ignored (zero findings)
            self.assertFalse(any(f["folder_rel_path"] == rel_q for f in all_open))

            # Verify Bukem & The Peshay preserved (zero MULTI_ARTIST_NON_VA_SPLIT finding)
            self.assertFalse(
                any(
                    f["folder_rel_path"] == rel_joint
                    and f["detector_code"] == "MULTI_ARTIST_NON_VA_SPLIT"
                    for f in all_open
                )
            )

            # Verify ._33bpm.mp3 + M4A-as-MP3 + Corrupt MPEG all caught with auto_delete=False
            ad_findings = [f for f in all_open if f["detector_code"] == "APPLEDOUBLE_OR_CORRUPT"]
            ad_kinds = {f["details"].get("kind") for f in ad_findings}
            self.assertIn("appledouble", ad_kinds)
            self.assertIn("m4a_as_mp3", ad_kinds)
            self.assertIn("corrupt_audio", ad_kinds)
            self.assertTrue(all(f["proposed_diff"].get("auto_delete") is False for f in ad_findings))

            # Verify dismissal persistence across re-runs for URGH! A Music War
            urgh_findings = [
                f for f in all_open if f["folder_rel_path"] == rel_urgh
            ]
            self.assertEqual(len(urgh_findings), 1)
            urgh_id = urgh_findings[0]["id"]
            dismissed = dismiss_music_audit_finding(
                urgh_id,
                reason="Legitimate single-track VA compilation excerpt",
                db_path=db_path,
            )
            self.assertIsNotNone(dismissed)
            self.assertEqual(dismissed["status"], "dismissed")

            # Re-run audit — URGH! must stay dismissed, NOT resurface in open
            rerun = run_music_audit(db_path=db_path)
            self.assertEqual(rerun["total_dismissed"], 1)
            open_after = list_music_audit_findings(db_path=db_path, status="open", page_size=200)["items"]
            self.assertFalse(any(f["folder_rel_path"] == rel_urgh for f in open_after))
            dismissed_list = list_music_audit_findings(db_path=db_path, status="dismissed")["items"]
            self.assertEqual(len(dismissed_list), 1)
            self.assertEqual(
                dismissed_list[0]["dismissed_reason"],
                "Legitimate single-track VA compilation excerpt",
            )

            # Reopen restores it to open
            reopened = reopen_music_audit_finding(urgh_id, db_path=db_path)
            self.assertIsNotNone(reopened)
            self.assertEqual(reopened["status"], "open")

    def test_dismissed_findings_survive_full_sovereignty_rescan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "rescan.db"
            music_root = Path(tmp) / "music"
            album_dir = music_root / "Various Artists" / "URGH! A Music War"
            album_dir.mkdir(parents=True)
            (album_dir / "._ghost.mp3").write_bytes(b"appledouble")
            # Write disguised M4A-as-MP3 so scanner indexes header_error cleanly
            (album_dir / "01 Track.mp3").write_bytes(b"\x00\x00\x00\x18ftypM4A \x00\x00\x00\x00M4A isom")

            init_db(db_path)
            scan_music_sovereignty(music_root=music_root, db_path=db_path)
            run_music_audit(db_path=db_path)
            findings = list_music_audit_findings(db_path=db_path, status="open")["items"]
            ad = next(f for f in findings if f["details"].get("filename") == "._ghost.mp3")

            dismiss_music_audit_finding(ad["id"], reason="Keep resource fork for test", db_path=db_path)

            # Re-scan deletes and recreates music_folders — dismissed fingerprint must survive
            scan_music_sovereignty(music_root=music_root, db_path=db_path)
            rerun = run_music_audit(db_path=db_path)
            self.assertEqual(rerun["total_dismissed"], 1)
            open_after = list_music_audit_findings(db_path=db_path, status="open")["items"]
            self.assertFalse(any(f["details"].get("filename") == "._ghost.mp3" for f in open_after))


@unittest.skipIf(TestClient is None or fastapi_app is None, "FastAPI TestClient not available")
class TestMmPass2ApiEndpoints(unittest.TestCase):
    def test_audit_and_disc_normalization_fastapi_routes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "api_pass2.db"
            init_db(db_path)
            root = Path(tmp) / "music"

            with db_write_session(db_path) as conn:
                rel = "PFM/(GLR019) One & Only"
                fid = _seed_folder(
                    conn,
                    rel_path=rel,
                    abs_path=(root / rel).as_posix(),
                    parent_rel_path="PFM",
                    parsed_artist="PFM",
                    parsed_album="One & Only",
                    catalog_id="GLR019",
                )
                _seed_track(
                    conn,
                    folder_id=fid,
                    cluster_root_rel_path=rel,
                    rel_path=f"{rel}/01 One & Only.flac",
                    abs_path=(root / rel / "01 One & Only.flac").as_posix(),
                    artist="PFM",
                    album_artist="DJ DB",
                    album="One & Only",
                    title="One & Only",
                )

                box_rel = "Miles Davis/Box"
                _seed_folder(
                    conn,
                    rel_path=box_rel,
                    abs_path=(root / box_rel).as_posix(),
                    role=FolderRole.BOX_SET_ROOT.value,
                    parent_rel_path="Miles Davis",
                    parsed_artist="Miles Davis",
                    parsed_album="Box",
                )
                cd1_id = _seed_folder(
                    conn,
                    rel_path=f"{box_rel}/CD 1",
                    abs_path=(root / box_rel / "CD 1").as_posix(),
                    role=FolderRole.DISC_SUBFOLDER.value,
                    parent_rel_path=box_rel,
                    cluster_root_rel_path=box_rel,
                    disc_no=1,
                )
                _seed_track(
                    conn,
                    folder_id=cd1_id,
                    cluster_root_rel_path=box_rel,
                    rel_path=f"{box_rel}/CD 1/01 Track.flac",
                    abs_path=(root / box_rel / "CD 1" / "01 Track.flac").as_posix(),
                    artist="Miles Davis",
                    album_artist="Miles Davis",
                    album="Box",
                    title="Track",
                    track_no=1,
                    disc_no=1,
                )

            old_db = os.environ.get("MEDIA_MEDIC_DB")
            try:
                os.environ["MEDIA_MEDIC_DB"] = str(db_path)
                client = TestClient(fastapi_app)

                r_run = client.post("/api/music/audit/run")
                self.assertEqual(r_run.status_code, 200)
                body_run = r_run.json()
                self.assertEqual(body_run["status"], "completed")
                self.assertGreaterEqual(body_run["total_open"], 1)

                r_list = client.get("/api/music/audit/findings?code=SINGLE_ARTIST_AA_MISMATCH&severity=HIGH")
                self.assertEqual(r_list.status_code, 200)
                body_list = r_list.json()
                self.assertEqual(body_list["total"], 1)
                fid_item = body_list["items"][0]["id"]

                # Invalid filter returns 400
                r_bad = client.get("/api/music/audit/findings?code=NOT_A_REAL_CODE")
                self.assertEqual(r_bad.status_code, 400)

                # Dismiss & verify
                r_dis = client.post(
                    f"/api/music/audit/findings/{fid_item}/dismiss",
                    json={"reason": "Verified test exception"},
                )
                self.assertEqual(r_dis.status_code, 200)
                self.assertEqual(r_dis.json()["status"], "dismissed")

                # 404 on nonexistent finding
                r_404 = client.post("/api/music/audit/findings/999999/dismiss", json={})
                self.assertEqual(r_404.status_code, 404)

                # Reopen
                r_reopen = client.post(f"/api/music/audit/findings/{fid_item}/reopen")
                self.assertEqual(r_reopen.status_code, 200)
                self.assertEqual(r_reopen.json()["status"], "open")

                # Disc normalization preview
                r_disc = client.get("/api/music/disc-normalization/preview?mode=TAG_ONLY")
                self.assertEqual(r_disc.status_code, 200)
                disc_json = r_disc.json()
                self.assertFalse(disc_json["summary"]["relocate_files"])
                self.assertGreaterEqual(disc_json["summary"]["legacy_disc_renames"], 1)
            finally:
                if old_db is None:
                    os.environ.pop("MEDIA_MEDIC_DB", None)
                else:
                    os.environ["MEDIA_MEDIC_DB"] = old_db


if __name__ == "__main__":
    unittest.main()
