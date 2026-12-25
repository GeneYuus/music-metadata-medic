from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.main import app


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_health_endpoint_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "api_health.db"
    monkeypatch.setenv("MUSIC_CURATOR_DB_PATH", str(db_file))
    monkeypatch.setenv("MUSIC_CURATOR_ROOTS", f"jellyfin={tmp_path / 'missing_lib'}")

    with TestClient(app) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        payload = resp.json()
        assert payload["status"] == "ok"
        assert payload["mode"] == "read-only"
        assert payload["db_mode"] == "wal"
        assert payload["mounts"][0]["read_only_enforced"] is True
        assert payload["mounts"][0]["exists"] is False


def test_scan_and_audit_endpoints_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "api_e2e.db"
    lib_dir = tmp_path / "music_ro"
    album_dir = lib_dir / "Artist" / "Lonely Single"
    album_dir.mkdir(parents=True)
    track_file = album_dir / "01-lone.flac"
    track_file.write_bytes(b"synthetic-flac-fixture")

    monkeypatch.setenv("MUSIC_CURATOR_DB_PATH", str(db_file))
    monkeypatch.setenv("MUSIC_CURATOR_ROOTS", f"jellyfin={lib_dir}")
    monkeypatch.setattr(
        "backend.scanner.mutagen.File",
        lambda p, easy=False: SimpleNamespace(
            info=SimpleNamespace(bitrate=960_000),
            tags={
                "artist": ["Aphex Twin"],
                "album": ["Lonely Single"],
                "title": ["Xtal"],
                "tracknumber": ["1"],
                "date": ["1992"],
            },
        ),
    )

    with TestClient(app) as client:
        # Clean empty zero-state before scan
        pre_summary = client.get("/api/audit/summary").json()
        assert pre_summary["total_tracks"] == 0

        # Trigger background scan (TestClient executes FastAPI background tasks synchronously)
        scan_resp = client.post("/api/scan")
        assert scan_resp.status_code == 202

        status_resp = client.get("/api/scan/status").json()
        assert status_resp["status"] == "completed"
        assert status_resp["total_files"] == 1
        assert status_resp["scanned_files"] == 1

        summary = client.get("/api/audit/summary").json()
        assert summary["total_tracks"] == 1
        assert summary["split_albums_count"] == 1
        assert summary["missing_album_artist_count"] == 1

        albums_resp = client.get("/api/audit/albums", params={"filter": "split_album"}).json()
        assert albums_resp["total"] == 1
        assert albums_resp["items"][0]["album"] == "Lonely Single"
        assert albums_resp["items"][0]["tracks"][0]["path"].endswith("01-lone.flac")

        artists_resp = client.get("/api/audit/artists", params={"q": "aphex"}).json()
        assert artists_resp["total"] == 1
        assert artists_resp["items"][0]["canonical_display"] == "Aphex Twin"


def test_compose_snippet_strictly_readonly_and_tugtainer_safe():
    compose_path = PROJECT_ROOT / "docker-compose.snippet.yml"
    content = compose_path.read_text(encoding="utf-8")

    # Unified MM forward-slash mounts (Tugtainer safe)
    assert "D:/Jellymedia/Music:/media/music:rw" in content
    assert "D:/Jellymedia/Movies:/media/movies:rw" in content
    assert "D:/Jellymedia/TV:/media/tv:rw" in content
    assert "C:/Temp/media-medic:/staging:rw" in content
    assert "D:\\" not in content

    # Container invariants
    assert "media-medic:" in content
    assert '"3090:3090"' in content
    assert "media_medic_data:/data" in content
    assert 'dev.quenary.tugtainer.protected: "true"' in content
    assert "America/New_York" in content
    assert "curl -fsS http://127.0.0.1:3090/api/health" in content
    assert "wget" not in content


def test_powershell_script_is_ps51_compatible():
    ps_path = PROJECT_ROOT / "scripts" / "deploy-pass1.ps1"
    raw_bytes = ps_path.read_bytes()
    # Must be UTF-8 without BOM
    assert not raw_bytes.startswith(b"\xef\xbb\xbf")
    text = raw_bytes.decode("utf-8")
    # No Bash/PS7 && chaining
    assert "&&" not in text
    assert "UTF8Encoding($false)" in text
    assert "docker compose -f $ComposeFile config --quiet" in text
