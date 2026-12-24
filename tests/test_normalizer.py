from __future__ import annotations

from backend.clusterer import cluster_albums, cluster_artists
from backend.normalizer import (
    build_target_path,
    canonicalize_leading_article,
    classify_artist_change,
    is_mechanical_batch_safe,
    normalize_artist_display,
    normalize_artist_key,
    sanitize_filename_segment,
    split_guest_credits,
)


def test_guest_credit_splitting_preserves_primary_artist():
    cases = [
        ("Artist A feat. Artist B", "Artist A", "Artist B"),
        ("Artist A ft. Artist B", "Artist A", "Artist B"),
        ("Artist A featuring Artist B", "Artist A", "Artist B"),
        ("Artist A with Artist B", "Artist A", "Artist B"),
        ("Artist A (feat. Artist B)", "Artist A", "Artist B"),
        ("Artist A x Artist B", "Artist A", "Artist B"),
        ("Miles Davis & John Coltrane", "Miles Davis", "John Coltrane"),
    ]
    for raw, expected_primary, expected_guest in cases:
        res = split_guest_credits(raw)
        assert res.was_split is True, f"Expected split for {raw}"
        assert res.primary == expected_primary
        assert res.guest == expected_guest


def test_protected_bands_are_never_split():
    # AC/DC slash band
    acdc_variants = ["AC/DC", "ac/dc", "AC-DC", "AC / DC"]
    for variant in acdc_variants:
        res = split_guest_credits(variant)
        assert res.was_split is False
        assert res.primary == "AC/DC"
        assert normalize_artist_display(variant) == "AC/DC"
        assert normalize_artist_key(variant) == "acdc"

    # Windows-safe path segment replaces slash while tags keep "AC/DC"
    assert sanitize_filename_segment("AC/DC") == "AC-DC"
    preview = build_target_path(
        "/music/jellyfin",
        "AC/DC",
        "Back in Black",
        1980,
        1,
        1,
        "Hells Bells",
        "/music/jellyfin/acdc/01.flac",
    )
    assert preview == "/music/jellyfin/AC-DC/Back in Black (1980)/1-01 - Hells Bells.flac"

    # Protected & duos / backing bands
    for band in [
        "Simon & Garfunkel",
        "Hall & Oates",
        "Tom Petty & The Heartbreakers",
        "Earth, Wind & Fire",
    ]:
        res = split_guest_credits(band)
        assert res.was_split is False, f"Should not split protected band: {band}"


def test_leading_article_prefers_natural_the():
    fixed, changed = canonicalize_leading_article("Beatles, The")
    assert changed is True
    assert fixed == "The Beatles"
    assert normalize_artist_display("Beatles, The") == "The Beatles"
    assert normalize_artist_key("The Beatles") == normalize_artist_key("Beatles, The")

    tracks = [
        {"id": 1, "album_artist": "Beatles, The", "artist": "Beatles, The"},
        {"id": 2, "album_artist": "Beatles, The", "artist": "Beatles, The"},
        {"id": 3, "album_artist": "The Beatles", "artist": "The Beatles"},
        {"id": 4, "album_artist": "the beatles ", "artist": "the beatles "},
    ]
    clusters, resolution = cluster_artists(tracks)
    assert len(clusters) == 1
    assert clusters[0].canonical_name == "The Beatles"
    assert resolution["Beatles, The"] == "The Beatles"
    assert resolution["the beatles "] == "The Beatles"


def test_smart_quotes_whitespace_and_casing_classification():
    raw = "  miles davis’s   band  "
    assert normalize_artist_display("  miles davis  ") == "Miles Davis"
    changes = set(classify_artist_change("  miles davis  ", "Miles Davis"))
    assert "whitespace" in changes
    assert "casing" in changes
    assert is_mechanical_batch_safe(changes, 98.0) is True
    assert is_mechanical_batch_safe(changes, 94.0) is False
    assert is_mechanical_batch_safe({"fuzzy_match"}, 98.0) is False
    assert "’" not in normalize_artist_display(raw)


def test_various_artists_compilation_and_multidisc_detection():
    compilation_tracks = [
        {
            "id": 1,
            "library_root": "jellyfin",
            "folder_path": "/music/jellyfin/Pulp Fiction",
            "path": "/music/jellyfin/Pulp Fiction/01.flac",
            "artist": "Dick Dale",
            "album_artist": None,
            "album": "Pulp Fiction OST",
            "title": "Misirlou",
            "track_no": 1,
            "disc_no": 1,
            "year": 1994,
        },
        {
            "id": 2,
            "library_root": "jellyfin",
            "folder_path": "/music/jellyfin/Pulp Fiction",
            "path": "/music/jellyfin/Pulp Fiction/02.flac",
            "artist": "Kool & The Gang",
            "album_artist": None,
            "album": "Pulp Fiction OST",
            "title": "Jungle Boogie",
            "track_no": 2,
            "disc_no": 1,
            "year": 1994,
        },
        {
            "id": 3,
            "library_root": "jellyfin",
            "folder_path": "/music/jellyfin/Pulp Fiction",
            "path": "/music/jellyfin/Pulp Fiction/03.flac",
            "artist": "Al Green",
            "album_artist": None,
            "album": "Pulp Fiction OST",
            "title": "Let's Stay Together",
            "track_no": 3,
            "disc_no": 1,
            "year": 1994,
        },
    ]
    _, res_map = cluster_artists(compilation_tracks)
    albums = cluster_albums(compilation_tracks, res_map)
    assert len(albums) == 1
    assert albums[0].is_compilation is True
    assert albums[0].target_album_artist == "Various Artists"

    # Multi-disc release across Disc 1 / Disc 2 subfolders
    multidisc_tracks = [
        {
            "id": 10,
            "library_root": "jellyfin",
            "folder_path": "/music/jellyfin/Pink Floyd/The Wall/Disc 1",
            "path": "/music/jellyfin/Pink Floyd/The Wall/Disc 1/01.flac",
            "artist": "Pink Floyd",
            "album_artist": "Pink Floyd",
            "album": "The Wall (Disc 1)",
            "title": "In the Flesh?",
            "track_no": 1,
            "disc_no": 1,
            "year": 1979,
        },
        {
            "id": 11,
            "library_root": "jellyfin",
            "folder_path": "/music/jellyfin/Pink Floyd/The Wall/Disc 2",
            "path": "/music/jellyfin/Pink Floyd/The Wall/Disc 2/01.flac",
            "artist": "Pink Floyd",
            "album_artist": "Pink Floyd",
            "album": "The Wall (Disc 2)",
            "title": "Hey You",
            "track_no": 1,
            "disc_no": 2,
            "year": 1979,
        },
    ]
    _, md_map = cluster_artists(multidisc_tracks)
    md_albums = cluster_albums(multidisc_tracks, md_map)
    assert len(md_albums) == 1
    assert md_albums[0].is_multi_disc is True
    assert md_albums[0].target_album == "The Wall"
    assert len(md_albums[0].tracks) == 2


def test_fuzzy_clustering_respects_threshold_and_guards():
    tracks = [
        {"id": 1, "album_artist": "Radiohead", "artist": "Radiohead"},
        {"id": 2, "album_artist": "Radiohed", "artist": "Radiohed"},
        {"id": 3, "album_artist": "M83", "artist": "M83"},
        {"id": 4, "album_artist": "M84", "artist": "M84"},
    ]
    clusters, res = cluster_artists(tracks, similarity_threshold=90.0)
    # Radiohead + Radiohed (~94%) merge, while M83 & M84 stay distinct
    canon_names = {c.canonical_name for c in clusters}
    assert "Radiohead" in canon_names
    assert res["Radiohed"] == "Radiohead"
    assert res["M83"] != res["M84"]
