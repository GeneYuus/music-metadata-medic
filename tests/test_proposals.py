from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.db import db_session, init_db
from backend.main import app
from backend.musicbrainz import MusicBrainzClient
from backend.proposals import generate_proposals


def _snapshot_tree(root: Path) -> dict[str, tuple[int, float, bytes]]:
    snap: dict[str, tuple[int, float, bytes]] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            st = p.stat()
            snap[p.relative_to(root).as_posix()] = (st.st_size, st.st_mtime, p.read_bytes())
    return snap


def test_musicbrainz_rate_limit_and_offline_fallback():
    now = [100.0]
    sleeps: list[float] = []

    def fake_clock() -> float:
        return now[0]

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    def handler(request: httpx.Request) -> httpx.Response:
        assert "music-curator" in request.headers.get("User-Agent", "")
        assert request.url.host == "musicbrainz.org"
        return httpx.Response(
            200,
            json={
                "releases": [
                    {
                        "id": "11111111-2222-3333-4444-555555555555",
                        "title": "Kind of Blue",
                        "score": 100,
                        "date": "1959-08-17",
                        "track-count": 5,
                        "artist-credit": [{"name": "Miles Davis", "joinphrase": ""}],
                    }
                ]
            },
        )

    client = MusicBrainzClient(
        enabled=True,
        min_interval_sec=1.05,
        clock_fn=fake_clock,
        sleep_fn=fake_sleep,
        transport=httpx.MockTransport(handler),
    )

    first = client.lookup_release("Miles Davis", "Kind of Blue", track_count=5)
    assert first is not None
    assert first.year == 1959
    assert first.release_id == "11111111-2222-3333-4444-555555555555"
    assert sleeps == []

    # Second uncached query immediately after must trigger rate-limit sleep >= 1.0s
    second = client.lookup_release("Miles Davis", "Bitches Brew", track_count=6)
    assert second is not None
    assert len(sleeps) == 1
    assert sleeps[0] >= 1.0

    # Offline / network error fallback returns None gracefully
    def fail_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    offline_client = MusicBrainzClient(
        enabled=True,
        clock_fn=fake_clock,
        sleep_fn=fake_sleep,
        transport=httpx.MockTransport(fail_handler),
    )
    assert offline_client.lookup_release("Aphex Twin", "Selected Ambient Works") is None

    # Disabled client makes zero requests
    disabled_client = MusicBrainzClient(enabled=False)
    assert disabled_client.lookup_release("Miles Davis", "Kind of Blue") is None


def test_pass2_proposals_lifecycle_aliases_and_strict_readonly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    db_file = tmp_path / "pass2_e2e.db"
    lib_dir = tmp_path / "music_ro"

    f1 = lib_dir / "Miles Davis" / "Kind of Blue" / "01-so-what.flac"
    f2 = lib_dir / "Miles Davis feat Coltrane" / "Kind of Blue" / "02-freddie.flac"
    f3 = lib_dir / "miles davis" / "In a Silent Way" / "01-shhh.flac"
    for f in (f1, f2, f3):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(f"synthetic-audio-{f.name}".encode("utf-8"))

    before_snapshot = _snapshot_tree(lib_dir)

    tags_by_name = {
        "01-so-what.flac": {
            "artist": ["Miles Davis"],
            "albumartist": ["Miles Davis"],
            "album": ["Kind of Blue"],
            "title": ["So What"],
            "tracknumber": ["1"],
            "date": ["1959"],
        },
        "02-freddie.flac": {
            "artist": ["Miles Davis feat. John Coltrane"],
            "albumartist": ["Miles Davis feat. John Coltrane"],
            "album": ["Kind of Blue"],
            "title": ["Freddie Freeloader"],
            "tracknumber": ["2"],
            "date": ["1959"],
        },
        "01-shhh.flac": {
            "artist": ["miles davis"],
            "albumartist": ["miles davis"],
            "album": ["In a Silent Way"],
            "title": ["Shhh/Peaceful"],
            "tracknumber": ["1"],
            "date": ["1969"],
        },
    }

    monkeypatch.setenv("MUSIC_CURATOR_DB_PATH", str(db_file))
    monkeypatch.setenv("MUSIC_CURATOR_ROOTS", f"jellyfin={lib_dir}")
    monkeypatch.setattr(
        "backend.scanner.mutagen.File",
        lambda p, easy=False: SimpleNamespace(
            info=SimpleNamespace(bitrate=920_000),
            tags=tags_by_name[Path(p).name],
        ),
    )

    with TestClient(app) as client:
        # 1. Health reports pass-2 and read-only
        health = client.get("/api/health").json()
        assert health["pass_stage"] == "pass-2"
        assert health["mode"] == "read-only"

        # 2. Scan library read-only
        assert client.post("/api/scan").status_code == 202
        assert client.get("/api/scan/status").json()["status"] == "completed"

        # 3. Generate proposals (offline default)
        gen = client.post(
            "/api/proposals/generate",
            json={"similarity_threshold": 90.0, "use_musicbrainz": False},
        )
        assert gen.status_code == 200
        gen_data = gen.json()
        assert gen_data["generated_count"] >= 2
        assert gen_data["artist_proposals_count"] >= 1
        assert gen_data["album_proposals_count"] >= 1

        # 4. Inspect proposals & verify track-level feat. Artist is preserved while Album Artist is cleaned
        pending = client.get("/api/proposals", params={"status": "pending"}).json()
        assert pending["total"] >= 2
        artist_props = [p for p in pending["items"] if p["kind"] == "artist_normalization"]
        album_props = [p for p in pending["items"] if p["kind"] == "album_consolidation"]
        assert len(artist_props) == 1
        artist_prop = artist_props[0]
        assert artist_prop["target_album_artist"] == "Miles Davis"
        assert artist_prop["batch_eligible"] is True

        feat_item = next(
            i for i in artist_prop["items"] if i["current_title"] == "Freddie Freeloader"
        )
        assert feat_item["proposed_album_artist"] == "Miles Davis"
        assert feat_item["proposed_artist"] == "Miles Davis feat. John Coltrane"

        # 5. Strict batch-approve approves ONLY mechanical >= 95% artist proposal, NOT multi-folder album consolidation
        batch_res = client.post("/api/proposals/batch-approve", json={"min_confidence": 95.0}).json()
        assert artist_prop["id"] in batch_res["approved_ids"]
        for ap in album_props:
            if ap["folder_count"] > 1:
                assert ap["id"] not in batch_res["approved_ids"]

        # 6. Inline edit an album consolidation proposal & verify target path recomputation
        kob_prop = next(p for p in album_props if p["target_album"] == "Kind of Blue")
        patched = client.patch(
            f"/api/proposals/{kob_prop['id']}",
            json={
                "status": "edited",
                "target_album_artist": "Miles Davis",
                "target_album": "Kind of Blue (Legacy)",
                "target_year": 1959,
            },
        )
        assert patched.status_code == 200
        patched_data = patched.json()
        assert patched_data["status"] == "edited"
        assert all(
            "Miles Davis/Kind of Blue (Legacy) (1959)/" in item["proposed_path"]
            for item in patched_data["items"]
        )

        # 7. Canonical Artist Aliases CRUD
        alias_create = client.post(
            "/api/aliases",
            json={"canonical_name": "The Beatles", "alias_name": "Beatles, The"},
        )
        assert alias_create.status_code == 201
        alias_id = alias_create.json()["id"]

        aliases_list = client.get("/api/aliases").json()
        assert any(row["canonical_name"] == "The Beatles" for row in aliases_list["items"])

        alias_patch = client.patch(
            f"/api/aliases/{alias_id}",
            json={"canonical_name": "The Beatles", "alias_name": "Beatles, The (Remaster)"},
        )
        assert alias_patch.status_code == 200
        assert alias_patch.json()["alias_name"] == "Beatles, The (Remaster)"

        alias_del = client.delete(f"/api/aliases/{alias_id}")
        assert alias_del.status_code == 200
        assert alias_del.json()["deleted"] is True

    # 8. Confirm persistence across fresh SQLite connection (simulating container restart)
    init_db(db_file)
    with db_session(db_file) as conn:
        approved_rows = conn.execute(
            "SELECT status FROM proposals WHERE status IN ('approved', 'edited')"
        ).fetchall()
        assert len(approved_rows) >= 2

    # 9. Confirm ZERO filesystem writes occurred on /music/* during Pass 2
    after_snapshot = _snapshot_tree(lib_dir)
    assert after_snapshot == before_snapshot
