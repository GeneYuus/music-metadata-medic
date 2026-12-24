from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.db import db_session, init_db
from backend.scanner import execute_scan, extract_tags_readonly, normalize_artist_key


class _FakeFrame:
    def __init__(self, text: str):
        self.text = [text]


class _FakeID3Tags(dict):
    def getall(self, key: str):
        val = self.get(key)
        return [val] if val is not None else []


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_normalize_artist_key_micro_duplicates():
    assert normalize_artist_key("Miles Davis") == "miles davis"
    assert normalize_artist_key("  miles  davis  ") == "miles davis"
    assert normalize_artist_key("Miles Davis feat. John Coltrane") == "miles davis"
    assert normalize_artist_key("The Miles Davis") == "miles davis"
    assert normalize_artist_key("AC/DC") == "acdc"
    assert normalize_artist_key("ac-dc") == "acdc"


def test_extract_tags_dsf_flac_mp3_readonly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    flac_file = tmp_path / "01-so-what.flac"
    mp3_file = tmp_path / "02-freddie.mp3"
    dsf_file = tmp_path / "03-blue-in-green.dsf"

    for f, payload in (
        (flac_file, b"fLaC-fixture-bytes"),
        (mp3_file, b"ID3-mp3-fixture-bytes"),
        (dsf_file, b"DSD-dsf-fixture-bytes"),
    ):
        f.write_bytes(payload)

    tag_map = {
        str(flac_file): SimpleNamespace(
            info=SimpleNamespace(bitrate=920_000),
            tags={
                "artist": ["Miles Davis"],
                "albumartist": ["Miles Davis"],
                "album": ["Kind of Blue"],
                "title": ["So What"],
                "tracknumber": ["1/5"],
                "discnumber": ["1/1"],
                "date": ["1959-08-17"],
            },
        ),
        str(mp3_file): SimpleNamespace(
            info=SimpleNamespace(bitrate=320_000),
            tags=_FakeID3Tags(
                {
                    "TPE1": _FakeFrame("Miles Davis feat. Cannonball Adderley"),
                    "TALB": _FakeFrame("Kind of Blue"),
                    "TIT2": _FakeFrame("Freddie Freeloader"),
                    "TRCK": _FakeFrame("2/5"),
                    "TDRC": _FakeFrame("1959"),
                }
            ),
        ),
        str(dsf_file): SimpleNamespace(
            info=SimpleNamespace(bitrate=5_644_800),
            tags=_FakeID3Tags(
                {
                    "TPE1": _FakeFrame("miles davis"),
                    "TPE2": _FakeFrame("Miles Davis"),
                    "TALB": _FakeFrame("Kind of Blue"),
                    "TIT2": _FakeFrame("Blue in Green"),
                    "TRCK": _FakeFrame("3"),
                    "TPOS": _FakeFrame("1"),
                    "TYER": _FakeFrame("1959"),
                }
            ),
        ),
    }

    monkeypatch.setattr("backend.scanner.mutagen.File", lambda p, easy=False: tag_map[str(p)])

    flac_rec = extract_tags_readonly(flac_file, "jellyfin")
    assert flac_rec["format"] == "flac"
    assert flac_rec["artist"] == "Miles Davis"
    assert flac_rec["album_artist"] == "Miles Davis"
    assert flac_rec["track_no"] == 1
    assert flac_rec["year"] == 1959
    assert flac_rec["bitrate"] == 920

    mp3_rec = extract_tags_readonly(mp3_file, "jellyfin")
    assert mp3_rec["format"] == "mp3"
    assert mp3_rec["album_artist"] is None
    assert mp3_rec["artist"] == "Miles Davis feat. Cannonball Adderley"
    assert mp3_rec["track_no"] == 2
    assert mp3_rec["bitrate"] == 320

    dsf_rec = extract_tags_readonly(dsf_file, "jellyfin")
    assert dsf_rec["format"] == "dsf"
    assert dsf_rec["artist"] == "miles davis"
    assert dsf_rec["album_artist"] == "Miles Davis"
    assert dsf_rec["track_no"] == 3
    assert dsf_rec["bitrate"] == 5644


def test_audit_detectors_and_readonly_invariance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    lib_dir = tmp_path / "jellyfin"
    split_dir = lib_dir / "ArtistA" / "Fragmented EP"
    conflict_dir = lib_dir / "ArtistB" / "Shared Album"
    clean_dir = lib_dir / "ArtistC" / "Clean Record"
    for d in (split_dir, conflict_dir, clean_dir):
        d.mkdir(parents=True)

    f_split = split_dir / "01.flac"
    f_conf_1 = conflict_dir / "01.mp3"
    f_conf_2 = conflict_dir / "02.mp3"
    f_conf_3 = conflict_dir / "03.dsf"
    f_clean_1 = clean_dir / "01.flac"
    f_clean_2 = clean_dir / "02.flac"
    f_clean_3 = clean_dir / "03.flac"

    all_files = [f_split, f_conf_1, f_conf_2, f_conf_3, f_clean_1, f_clean_2, f_clean_3]
    for f in all_files:
        f.write_bytes(f"audio-bytes-{f.name}".encode("utf-8"))

    hashes_before = {f: _file_sha256(f) for f in all_files}
    mtimes_before = {f: f.stat().st_mtime_ns for f in all_files}

    fake_library = {
        str(f_split): SimpleNamespace(
            info=SimpleNamespace(bitrate=850_000),
            tags={"artist": ["Radiohead"], "albumartist": ["Radiohead"], "album": ["Fragmented EP"], "title": ["Track 1"]},
        ),
        str(f_conf_1): SimpleNamespace(
            info=SimpleNamespace(bitrate=320_000),
            tags=_FakeID3Tags({"TPE1": _FakeFrame("Miles Davis"), "TPE2": _FakeFrame("Miles Davis"), "TALB": _FakeFrame("Shared Album"), "TIT2": _FakeFrame("One")}),
        ),
        str(f_conf_2): SimpleNamespace(
            info=SimpleNamespace(bitrate=320_000),
            tags=_FakeID3Tags({"TPE1": _FakeFrame("miles davis feat. John Coltrane"), "TALB": _FakeFrame("Shared Album"), "TIT2": _FakeFrame("Two")}),
        ),
        str(f_conf_3): SimpleNamespace(
            info=SimpleNamespace(bitrate=5_644_800),
            tags=_FakeID3Tags({"TPE1": _FakeFrame("Miles Davis"), "TPE2": _FakeFrame("Miles Davis Quartet"), "TALB": _FakeFrame("Shared Album"), "TIT2": _FakeFrame("Three")}),
        ),
        str(f_clean_1): SimpleNamespace(
            info=SimpleNamespace(bitrate=900_000),
            tags={"artist": ["Boards of Canada"], "albumartist": ["Boards of Canada"], "album": ["Clean Record"], "title": ["A"]},
        ),
        str(f_clean_2): SimpleNamespace(
            info=SimpleNamespace(bitrate=900_000),
            tags={"artist": ["Boards of Canada"], "albumartist": ["Boards of Canada"], "album": ["Clean Record"], "title": ["B"]},
        ),
        str(f_clean_3): SimpleNamespace(
            info=SimpleNamespace(bitrate=900_000),
            tags={"artist": ["Boards of Canada"], "albumartist": ["Boards of Canada"], "album": ["Clean Record"], "title": ["C"]},
        ),
    }

    monkeypatch.setattr("backend.scanner.mutagen.File", lambda p, easy=False: fake_library[str(p)])

    db_file = tmp_path / "test_curator.db"
    init_db(db_file)
    run_id = execute_scan(db_path=db_file, roots=[("jellyfin", lib_dir)])

    with db_session(db_file) as conn:
        track_count = conn.execute("SELECT COUNT(*) FROM tracks WHERE scan_run_id = ?", (run_id,)).fetchone()[0]
        assert track_count == 7

        issues = conn.execute(
            "SELECT issue_type, display_name, details_json FROM audit_issues WHERE scan_run_id = ?",
            (run_id,),
        ).fetchall()

    by_type: dict[str, list[dict]] = {}
    for row in issues:
        by_type.setdefault(row["issue_type"], []).append(
            {"display_name": row["display_name"], "details": json.loads(row["details_json"])}
        )

    split_names = {item["display_name"] for item in by_type.get("split_album", [])}
    assert "Fragmented EP" in split_names
    assert "Shared Album" in split_names
    assert "Clean Record" not in split_names

    missing_items = by_type.get("missing_album_artist", [])
    assert len(missing_items) == 1
    assert missing_items[0]["details"]["title" if "title" in missing_items[0]["details"] else "album"] == "Shared Album"

    dup_items = by_type.get("artist_duplicate", [])
    assert any(item["details"]["artist_key"] == "miles davis" for item in dup_items)

    # Confirm Pass 1 strictly read-only invariant (zero byte or mtime modifications)
    for f in all_files:
        assert _file_sha256(f) == hashes_before[f]
        assert f.stat().st_mtime_ns == mtimes_before[f]
