from __future__ import annotations

import io
import os
import struct
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, TALB, TDRC, TIT2, TPE1, TPE2, TPOS, TRCK
from PIL import Image

from backend.artwork import MAX_ARTWORK_BYTES, MAX_ARTWORK_DIM, extract_embedded_artwork, inspect_embedded_artwork
from backend.db import db_session, init_db
from backend.main import app
from backend.rollback import rollback_execution_batch
from backend.scanner import execute_scan, extract_tags_readonly
from backend.sync import trigger_jellyfin_refresh
from backend.writer import ensure_within_roots


def _build_minimal_flac_bytes() -> bytes:
    """Construct a valid minimal 1-frame FLAC file readable and writable by mutagen."""
    # STREAMINFO metadata block (34 bytes), marked as last-metadata-block (0x80)
    # min_block=4096, max_block=4096, min_frame=0, max_frame=0,
    # sample_rate=44100 (20 bits), channels-1=1 (3 bits), bps-1=15 (5 bits), total_samples=0 (36 bits)
    streaminfo = bytearray(34)
    struct.pack_into(">HH", streaminfo, 0, 4096, 4096)
    # sample_rate=44100 (0x0AC44), channels=2 (1), bps=16 (15), total_samples=0
    packed_audio = (44100 << 44) | (1 << 41) | (15 << 36) | 0
    streaminfo[10:18] = packed_audio.to_bytes(8, "big")
    block_header = bytes([0x80, 0x00, 0x00, 34])
    return b"fLaC" + block_header + bytes(streaminfo)


def _build_minimal_mp3_bytes() -> bytes:
    """Construct a valid minimal MPEG1 Layer III frame readable and writable by mutagen."""
    # Frame header: 0xFF 0xFB (sync + MPEG1 Layer3 no CRC), 0x90 (128kbps, 44.1kHz), 0x00
    # Frame size = int(144 * 128000 / 44100) = 417 bytes
    frame = bytes([0xFF, 0xFB, 0x90, 0x00]) + (b"\x00" * 413)
    return frame * 4


def _build_oversized_png_bytes(width: int = 1400, height: int = 1400) -> bytes:
    """Create a noisy RGB PNG exceeding both 800x800 pixels and 500 KB."""
    raw_pixels = os.urandom(width * height * 3)
    img = Image.frombytes("RGB", (width, height), raw_pixels)
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=1)
    data = buf.getvalue()
    assert len(data) > MAX_ARTWORK_BYTES
    return data


def _create_flac_track(
    path: Path,
    *,
    artist: str,
    album_artist: str | None,
    album: str,
    title: str,
    track_no: int,
    disc_no: int | None = None,
    year: int | None = None,
    artwork_bytes: bytes | None = None,
    artwork_mime: str = "image/png",
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_build_minimal_flac_bytes())
    audio = FLAC(str(path))
    audio["artist"] = [artist]
    if album_artist is not None:
        audio["albumartist"] = [album_artist]
    audio["album"] = [album]
    audio["title"] = [title]
    audio["tracknumber"] = [str(track_no)]
    if disc_no is not None:
        audio["discnumber"] = [str(disc_no)]
    if year is not None:
        audio["date"] = [str(year)]
    if artwork_bytes is not None:
        pic = Picture()
        pic.type = 3
        pic.mime = artwork_mime
        pic.desc = "Front Cover"
        with Image.open(io.BytesIO(artwork_bytes)) as img:
            pic.width, pic.height = img.size
        pic.depth = 24
        pic.data = artwork_bytes
        audio.add_picture(pic)
    audio.save()


def _create_mp3_track(
    path: Path,
    *,
    artist: str,
    album_artist: str | None,
    album: str,
    title: str,
    track_no: int,
    disc_no: int | None = None,
    year: int | None = None,
    artwork_bytes: bytes | None = None,
    artwork_mime: str = "image/png",
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_build_minimal_mp3_bytes())
    id3 = ID3()
    id3.add(TPE1(encoding=3, text=[artist]))
    if album_artist is not None:
        id3.add(TPE2(encoding=3, text=[album_artist]))
    id3.add(TALB(encoding=3, text=[album]))
    id3.add(TIT2(encoding=3, text=[title]))
    id3.add(TRCK(encoding=3, text=[str(track_no)]))
    if disc_no is not None:
        id3.add(TPOS(encoding=3, text=[str(disc_no)]))
    if year is not None:
        id3.add(TDRC(encoding=3, text=[str(year)]))
    if artwork_bytes is not None:
        id3.add(APIC(encoding=3, mime=artwork_mime, type=3, desc="Front Cover", data=artwork_bytes))
    id3.save(str(path), v2_version=4)


def test_e2e_scan_propose_approve_execute_verify_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Full Pass 3 End-to-End Safety Gate on an isolated temporary library:
      Scan -> Propose -> Approve -> Execute (Tags + Control4 Art Cap + Moves + Sidecars + Control4 Mirror)
      -> Verify Mutated Tags, Artwork & Paths -> Rollback -> Verify Exact Tag/Artwork/Path Restoration.
    """
    jf_root = tmp_path / "jellyfin"
    c4_root = tmp_path / "control4"
    db_path = tmp_path / "data" / "music_curator.db"
    art_backup_dir = tmp_path / "data" / "rollback_art"

    oversized_png = _build_oversized_png_bytes(1200, 1200)

    # 1. Seed fragmented Jellyfin library:
    #    - FLAC with missing Album Artist, guest credit in Artist, oversized embedded art, and cover.jpg sidecar
    #    - MP3 in a separate fragmented folder with messy Album Artist casing ("miles davis")
    orig_flac = jf_root / "Unsorted" / "Kind of Blue Pt1" / "01_so_what.flac"
    orig_sidecar = orig_flac.parent / "cover.jpg"
    orig_mp3 = jf_root / "Unsorted" / "Kind of Blue Pt2" / "02_freddie.mp3"
    orig_acdc = jf_root / "Rock" / "Back in Black" / "01_hells_bells.flac"

    _create_flac_track(
        orig_flac,
        artist="Miles Davis feat. John Coltrane",
        album_artist=None,
        album="Kind of Blue",
        title="So What",
        track_no=1,
        disc_no=1,
        year=1959,
        artwork_bytes=oversized_png,
        artwork_mime="image/png",
    )
    orig_sidecar_bytes = b"\xff\xd8\xff\xe0SIDECAR_COVER_BYTES"
    orig_sidecar.write_bytes(orig_sidecar_bytes)

    _create_mp3_track(
        orig_mp3,
        artist="Miles Davis",
        album_artist="miles davis",
        album="Kind of Blue",
        title="Freddie Freeloader",
        track_no=2,
        disc_no=1,
        year=1959,
        artwork_bytes=oversized_png,
        artwork_mime="image/png",
    )

    _create_flac_track(
        orig_acdc,
        artist="AC/DC",
        album_artist="ac-dc",
        album="Back in Black",
        title="Hells Bells",
        track_no=1,
        disc_no=1,
        year=1980,
    )

    # 2. Seed parallel Control4 FLAC track (must be mirrored in-place without moving its folder!)
    orig_c4_flac = c4_root / "JazzArchive" / "KOB" / "Track01_SoWhat.flac"
    _create_flac_track(
        orig_c4_flac,
        artist="Miles Davis feat. John Coltrane",
        album_artist="miles davis",
        album="Kind of Blue",
        title="So What",
        track_no=1,
        disc_no=1,
        year=1959,
        artwork_bytes=oversized_png,
        artwork_mime="image/png",
    )

    monkeypatch.setenv("MUSIC_CURATOR_DB_PATH", str(db_path))
    monkeypatch.setenv("MUSIC_CURATOR_ROLLBACK_ART_DIR", str(art_backup_dir))
    monkeypatch.setenv(
        "MUSIC_CURATOR_ROOTS",
        f"jellyfin={jf_root.as_posix()},control4={c4_root.as_posix()}",
    )

    init_db(db_path)

    with TestClient(app) as client:
        # Health confirms Pass 3 read-write on temp directories
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["pass_stage"] == "pass-3"
        assert health.json()["mode"] == "read-write"

        # Step A: Scan temp library
        execute_scan(db_path=db_path)

        # Step B: Generate normalization & consolidation proposals
        gen = client.post("/api/proposals/generate", json={"preserve_reviewed": False})
        assert gen.status_code == 200
        assert gen.json()["generated_count"] >= 2

        # Step C: Approve all generated proposals
        props = client.get("/api/proposals?status=pending").json()["items"]
        assert len(props) >= 2
        for prop in props:
            patch_res = client.patch(f"/api/proposals/{prop['id']}", json={"status": "approved"})
            assert patch_res.status_code == 200

        # Step D: Pre-flight verification
        preflight = client.get("/api/batches/preflight")
        assert preflight.status_code == 200
        pf_data = preflight.json()
        assert pf_data["ready_proposals_count"] >= 2
        assert pf_data["oversized_artwork_count"] >= 2
        assert pf_data["control4_mount_writable"] is True
        assert pf_data["control4_mirror_candidates"] >= 1

        # Step E: Execute approved batch (artwork cap + Control4 mirror + canonical relocation)
        exec_res = client.post(
            "/api/batches/execute",
            json={
                "optimize_artwork": True,
                "mirror_control4": True,
                "relocate_files": True,
            },
        )
        assert exec_res.status_code == 201
        batch = exec_res.json()
        batch_id = batch["id"]
        assert batch["status"] == "completed"
        assert batch["failed_items"] == 0
        assert batch["artwork_optimized_count"] >= 3  # FLAC + MP3 + mirrored Control4 FLAC
        assert batch["artwork_bytes_saved"] > 0
        assert batch["mirrored_items_count"] == 1

        # Step F: Verify mutated files on disk
        # Canonical Miles Davis paths exist & original fragmented paths are gone
        expected_flac = jf_root / "Miles Davis" / "Kind of Blue (1959)" / "1-01 - So What.flac"
        expected_mp3 = jf_root / "Miles Davis" / "Kind of Blue (1959)" / "1-02 - Freddie Freeloader.mp3"
        expected_acdc = jf_root / "AC-DC" / "Back in Black (1980)" / "1-01 - Hells Bells.flac"
        expected_sidecar = expected_flac.parent / "cover.jpg"

        assert expected_flac.is_file()
        assert expected_mp3.is_file()
        assert expected_acdc.is_file()
        assert expected_sidecar.is_file()
        assert expected_sidecar.read_bytes() == orig_sidecar_bytes
        assert not orig_flac.exists()
        assert not orig_mp3.exists()
        assert not orig_sidecar.exists()
        # Emptied source directories were pruned cleanly
        assert not orig_flac.parent.exists()
        assert not orig_mp3.parent.exists()

        # Verify updated tags (including preserving featured artist on track Artist!)
        flac_tags = extract_tags_readonly(expected_flac, "jellyfin")
        assert flac_tags["album_artist"] == "Miles Davis"
        assert flac_tags["artist"] == "Miles Davis feat. John Coltrane"
        assert flac_tags["album"] == "Kind of Blue"
        assert flac_tags["year"] == 1959

        mp3_tags = extract_tags_readonly(expected_mp3, "jellyfin")
        assert mp3_tags["album_artist"] == "Miles Davis"
        assert mp3_tags["artist"] == "Miles Davis"

        acdc_tags = extract_tags_readonly(expected_acdc, "jellyfin")
        assert acdc_tags["album_artist"] == "AC/DC"

        # Verify Control4 cover art cap (<= 800x800 and <= 500 KB JPEG)
        for art_file in (expected_flac, expected_mp3, orig_c4_flac):
            art_info = inspect_embedded_artwork(art_file)
            assert art_info.has_artwork is True
            assert art_info.width is not None and art_info.width <= MAX_ARTWORK_DIM
            assert art_info.height is not None and art_info.height <= MAX_ARTWORK_DIM
            assert art_info.size_bytes <= MAX_ARTWORK_BYTES
            assert art_info.mime == "image/jpeg"

        # Verify Control4 track mirrored tags in-place WITHOUT changing its folder path or duplicating into Jellyfin
        assert orig_c4_flac.is_file()
        c4_tags = extract_tags_readonly(orig_c4_flac, "control4")
        assert c4_tags["album_artist"] == "Miles Davis"
        assert c4_tags["artist"] == "Miles Davis feat. John Coltrane"
        assert len(list(jf_root.rglob("*.flac"))) == 2  # No Control4 duplicates created in Jellyfin

        # Verify original artwork backup files exist under /data/rollback_art
        assert any(art_backup_dir.iterdir())

        # Step G: Inspect batch history endpoints
        list_res = client.get("/api/batches")
        assert list_res.status_code == 200
        assert list_res.json()["total"] == 1

        detail_res = client.get(f"/api/batches/{batch_id}")
        assert detail_res.status_code == 200
        assert len(detail_res.json()["items"]) == batch["total_items"]

        # Step H: One-click Batch Rollback
        rb_res = client.post(f"/api/batches/{batch_id}/rollback")
        assert rb_res.status_code == 200
        rb_data = rb_res.json()
        assert rb_data["batch"]["status"] == "rolled_back"
        assert rb_data["failed_restorations"] == 0
        assert rb_data["restored_items"] == batch["total_items"]
        assert rb_data["restored_artwork_count"] >= 3
        assert rb_data["restored_sidecars_count"] == 1
        assert rb_data["reopened_proposals_count"] >= 2

        # Step I: Verify EXACT restoration of paths, sidecars, tags, and original artwork bytes!
        assert orig_flac.is_file()
        assert orig_mp3.is_file()
        assert orig_acdc.is_file()
        assert orig_sidecar.is_file()
        assert orig_sidecar.read_bytes() == orig_sidecar_bytes
        assert not expected_flac.exists()
        assert not expected_mp3.exists()
        assert not expected_acdc.exists()

        restored_flac_tags = extract_tags_readonly(orig_flac, "jellyfin")
        assert restored_flac_tags["album_artist"] is None  # Originally absent -> removed cleanly!
        assert restored_flac_tags["artist"] == "Miles Davis feat. John Coltrane"

        restored_mp3_tags = extract_tags_readonly(orig_mp3, "jellyfin")
        assert restored_mp3_tags["album_artist"] == "miles davis"

        restored_acdc_tags = extract_tags_readonly(orig_acdc, "jellyfin")
        assert restored_acdc_tags["album_artist"] == "ac-dc"

        restored_c4_tags = extract_tags_readonly(orig_c4_flac, "control4")
        assert restored_c4_tags["album_artist"] == "miles davis"

        # Byte-level original embedded cover art restoration verification
        for art_file in (orig_flac, orig_mp3, orig_c4_flac):
            restored_bytes, restored_mime = extract_embedded_artwork(art_file)
            assert restored_bytes == oversized_png
            assert restored_mime == "image/png"


def test_per_file_error_isolation_and_path_confinement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify missing files log per-file failures without aborting valid sibling tracks, and traversal is blocked."""
    jf_root = tmp_path / "jellyfin"
    db_path = tmp_path / "data" / "music_curator.db"
    good_track = jf_root / "Artist" / "Album" / "01_good.flac"
    vanished_track = jf_root / "Artist" / "Album" / "02_missing.flac"

    _create_flac_track(
        good_track,
        artist="The Beatles",
        album_artist="Beatles, The",
        album="Abbey Road",
        title="Come Together",
        track_no=1,
        year=1969,
    )
    _create_flac_track(
        vanished_track,
        artist="The Beatles",
        album_artist="Beatles, The",
        album="Abbey Road",
        title="Something",
        track_no=2,
        year=1969,
    )

    # Verify root confinement blocks directory traversal attempts
    with pytest.raises(PermissionError):
        ensure_within_roots(jf_root / ".." / "escape.flac", [jf_root])

    monkeypatch.setenv("MUSIC_CURATOR_DB_PATH", str(db_path))
    monkeypatch.setenv("MUSIC_CURATOR_ROOTS", f"jellyfin={jf_root.as_posix()}")
    init_db(db_path)

    with TestClient(app) as client:
        execute_scan(db_path=db_path)
        client.post("/api/proposals/generate", json={"preserve_reviewed": False})
        for prop in client.get("/api/proposals?status=pending").json()["items"]:
            client.patch(f"/api/proposals/{prop['id']}", json={"status": "approved"})

        # Simulate external deletion of track 2 before execution
        vanished_track.unlink()

        res = client.post(
            "/api/batches/execute",
            json={"optimize_artwork": False, "mirror_control4": False, "relocate_files": True},
        )
        assert res.status_code == 201
        batch = res.json()
        assert batch["status"] == "completed_with_errors"
        assert batch["succeeded_items"] == 1
        assert batch["failed_items"] == 1

        # Valid track still succeeded and can be rolled back cleanly
        expected_good = jf_root / "The Beatles" / "Abbey Road (1969)" / "1-01 - Come Together.flac"
        assert expected_good.is_file()

        with db_session(db_path) as conn:
            rb = rollback_execution_batch(conn, batch["id"])
            assert rb is not None
            assert rb.restored_items == 1
            assert good_track.is_file()


def test_jellyfin_sync_music_target_and_full_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify Jellyfin refresh targets the Music library virtual folder when found, else falls back to /Library/Refresh."""
    called_urls: list[str] = []

    def music_handler(request: httpx.Request) -> httpx.Response:
        called_urls.append(f"{request.method} {request.url.path}")
        assert request.headers.get("X-Emby-Token") == "secret-jf-token"
        if request.url.path == "/Library/VirtualFolders":
            return httpx.Response(
                200,
                json=[
                    {"Name": "Movies", "CollectionType": "movies", "ItemId": "mov-1"},
                    {"Name": "Music", "CollectionType": "music", "ItemId": "mus-42"},
                ],
            )
        if request.url.path == "/Items/mus-42/Refresh":
            return httpx.Response(204)
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(music_handler)) as mock_client:
        res = trigger_jellyfin_refresh(
            jellyfin_url="http://192.168.10.178:8096",
            api_key="secret-jf-token",
            client=mock_client,
        )
        assert res.ok is True
        assert res.status_code == 204
        assert res.target == "music_library"
        assert res.library_id == "mus-42"
        assert "POST /Items/mus-42/Refresh" in called_urls

    # Fallback when VirtualFolders has no music collection
    fallback_urls: list[str] = []

    def fallback_handler(request: httpx.Request) -> httpx.Response:
        fallback_urls.append(f"{request.method} {request.url.path}")
        if request.url.path == "/Library/VirtualFolders":
            return httpx.Response(200, json=[])
        if request.url.path == "/Library/Refresh":
            return httpx.Response(204)
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(fallback_handler)) as mock_client:
        res = trigger_jellyfin_refresh(
            jellyfin_url="http://192.168.10.178:8096",
            api_key="secret-jf-token",
            client=mock_client,
        )
        assert res.ok is True
        assert res.status_code == 204
        assert res.target == "full_library"
        assert "POST /Library/Refresh" in fallback_urls

    # Missing config raises ValueError cleanly
    monkeypatch.delenv("JELLYFIN_URL", raising=False)
    monkeypatch.delenv("JELLYFIN_API_KEY", raising=False)
    with pytest.raises(ValueError):
        trigger_jellyfin_refresh()


def test_enable_rw_pass3_script_is_ps51_compatible() -> None:
    project_root = Path(__file__).resolve().parent.parent
    ps_path = project_root / "scripts" / "enable-rw-pass3.ps1"
    raw_bytes = ps_path.read_bytes()
    # Must be UTF-8 without BOM
    assert not raw_bytes.startswith(b"\xef\xbb\xbf")
    text = raw_bytes.decode("utf-8")
    # Strictly PowerShell 5.1 compatible — no && chaining
    assert "&&" not in text
    assert "UTF8Encoding($false)" in text
    assert "docker compose -f $ComposeFile config --quiet" in text
    assert "JELLYFIN_URL" in text
    assert "JELLYFIN_API_KEY" in text

