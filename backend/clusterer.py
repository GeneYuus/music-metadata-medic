from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Optional

from .normalizer import (
    canonicalize_leading_article,
    classify_artist_change,
    clean_whitespace,
    detect_disc_from_folder,
    get_album_base_folder,
    is_various_artists,
    match_protected_artist,
    normalize_album_display,
    normalize_album_key,
    normalize_artist_display,
    normalize_artist_key,
    split_guest_credits,
)

try:
    from rapidfuzz import fuzz as _rf_fuzz
except ImportError:  # pragma: no cover - fallback when rapidfuzz wheel unavailable
    _rf_fuzz = None


def similarity_score(a: str, b: str) -> float:
    """Compute fuzzy artist similarity on [0, 100] using rapidfuzz with stdlib fallback."""
    if not a or not b:
        return 0.0
    if a == b:
        return 100.0
    if _rf_fuzz is not None:
        return float(_rf_fuzz.token_sort_ratio(a, b))
    a_sorted = " ".join(sorted(a.split()))
    b_sorted = " ".join(sorted(b.split()))
    return round(SequenceMatcher(None, a_sorted, b_sorted).ratio() * 100.0, 2)


@dataclass
class ArtistCluster:
    cluster_key: str
    canonical_name: str
    variants: dict[str, int] = field(default_factory=dict)
    max_fuzzy_score: float = 100.0
    min_fuzzy_score: float = 100.0
    matched_via_alias: bool = False
    has_fuzzy_merge: bool = False
    change_kinds: set[str] = field(default_factory=set)
    track_ids: list[int] = field(default_factory=list)


@dataclass
class AlbumCluster:
    cluster_key: str
    library_root: str
    target_album_artist: str
    target_album: str
    target_year: Optional[int]
    is_compilation: bool
    is_multi_disc: bool
    distinct_folders: list[str]
    distinct_album_artists: list[str]
    tracks: list[dict[str, Any]]
    provenance_chips: list[str] = field(default_factory=list)
    confidence_score: float = 95.0
    change_kinds: set[str] = field(default_factory=set)
    musicbrainz_release_id: Optional[str] = None


def _pick_canonical_display(
    variants: dict[str, int],
    alias_canonical: Optional[str] = None,
) -> str:
    """Choose best canonical artist name, prioritizing saved alias and natural leading 'The '."""
    if alias_canonical:
        return alias_canonical

    scored_candidates: list[tuple[int, int, str]] = []
    for raw_name, count in variants.items():
        if is_various_artists(raw_name):
            return "Various Artists"
        protected = match_protected_artist(raw_name)
        if protected:
            return protected

        normalized = normalize_artist_display(raw_name)
        if not normalized:
            continue

        # Quality score: prefer natural leading "The ", clean mixed case, no guest tokens
        split_res = split_guest_credits(raw_name)
        _, was_trailing_the = canonicalize_leading_article(split_res.primary)
        quality = 0
        if normalized.startswith("The "):
            quality += 30
        if not split_res.was_split:
            quality += 20
        if not was_trailing_the:
            quality += 10
        if clean_whitespace(raw_name) == normalized:
            quality += 15

        scored_candidates.append((quality, count, normalized))

    if not scored_candidates:
        return "Unknown Artist"

    # Aggregate frequency by normalized candidate so "The Beatles" wins across variants
    freq_by_norm: Counter[str] = Counter()
    best_quality_by_norm: dict[str, int] = {}
    for quality, count, norm in scored_candidates:
        freq_by_norm[norm] += count
        best_quality_by_norm[norm] = max(best_quality_by_norm.get(norm, -1), quality)

    # Prefer natural leading "The <X>" over bare "<X>" if both appear
    norms = list(freq_by_norm.keys())
    for norm in norms:
        if norm.startswith("The "):
            bare = norm[4:]
            if bare in best_quality_by_norm:
                best_quality_by_norm[norm] += 40

    ranked = sorted(
        freq_by_norm.keys(),
        key=lambda n: (-best_quality_by_norm[n], -freq_by_norm[n], n.lower()),
    )
    return ranked[0]


def _can_fuzzy_merge(key_a: str, key_b: str, threshold: float) -> tuple[bool, float]:
    if key_a == key_b:
        return True, 100.0
    if not key_a or not key_b:
        return False, 0.0
    if key_a == "various artists" or key_b == "various artists":
        return False, 0.0
    # Guard very short names (e.g. "M83" vs "M84" or "Air" vs "Aar")
    if min(len(key_a), len(key_b)) < 5:
        return False, 0.0
    # Guard numeric suffix differences (e.g. "blink 182" vs "blink 183")
    digits_a = "".join(ch for ch in key_a if ch.isdigit())
    digits_b = "".join(ch for ch in key_b if ch.isdigit())
    if digits_a != digits_b:
        return False, 0.0

    score = similarity_score(key_a, key_b)
    return score >= threshold, score


def cluster_artists(
    tracks: list[dict[str, Any]],
    alias_map: Optional[dict[str, str]] = None,
    similarity_threshold: float = 90.0,
) -> tuple[list[ArtistCluster], dict[str, str]]:
    """
    Cluster raw artist/album_artist strings via saved aliases, deterministic normalization,
    and rapidfuzz fuzzy similarity (default >= 90%).

    Returns:
      - list of ArtistCluster objects
      - resolution map {raw_name -> canonical_name}
    """
    alias_lookup: dict[str, str] = {}
    if alias_map:
        for raw_alias, canonical in alias_map.items():
            alias_lookup[clean_whitespace(raw_alias).lower()] = canonical
            norm_k = normalize_artist_key(raw_alias)
            if norm_k:
                alias_lookup.setdefault(norm_k, canonical)

    # Gather variant frequencies and associated track IDs
    variants_by_key: dict[str, Counter[str]] = defaultdict(Counter)
    track_ids_by_key: dict[str, set[int]] = defaultdict(set)
    alias_for_key: dict[str, str] = {}

    for track in tracks:
        tid = int(track["id"])
        observed = []
        if track.get("album_artist") and str(track["album_artist"]).strip():
            observed.append(str(track["album_artist"]))
        if track.get("artist") and str(track["artist"]).strip():
            observed.append(str(track["artist"]))

        for raw in observed:
            lowered = clean_whitespace(raw).lower()
            norm_k = normalize_artist_key(raw)
            if not norm_k:
                continue

            if lowered in alias_lookup:
                canonical = alias_lookup[lowered]
                canonical_key = normalize_artist_key(canonical) or norm_k
                variants_by_key[canonical_key][raw] += 1
                track_ids_by_key[canonical_key].add(tid)
                alias_for_key[canonical_key] = canonical
            elif norm_k in alias_lookup:
                canonical = alias_lookup[norm_k]
                canonical_key = normalize_artist_key(canonical) or norm_k
                variants_by_key[canonical_key][raw] += 1
                track_ids_by_key[canonical_key].add(tid)
                alias_for_key[canonical_key] = canonical
            else:
                variants_by_key[norm_k][raw] += 1
                track_ids_by_key[norm_k].add(tid)

    # Sort keys by descending total track count so canonical anchors form cluster seeds
    sorted_keys = sorted(
        variants_by_key.keys(),
        key=lambda k: (-sum(variants_by_key[k].values()), k),
    )

    merged_groups: list[dict[str, Any]] = []
    for key in sorted_keys:
        placed = False
        for group in merged_groups:
            ok, score = _can_fuzzy_merge(key, group["seed_key"], similarity_threshold)
            if ok:
                group["keys"].append(key)
                group["variants"].update(variants_by_key[key])
                group["track_ids"].update(track_ids_by_key[key])
                if key != group["seed_key"]:
                    group["has_fuzzy_merge"] = True
                    group["min_score"] = min(group["min_score"], score)
                    group["max_score"] = max(group["max_score"], score)
                if key in alias_for_key and not group["alias_canonical"]:
                    group["alias_canonical"] = alias_for_key[key]
                placed = True
                break
        if not placed:
            merged_groups.append(
                {
                    "seed_key": key,
                    "keys": [key],
                    "variants": Counter(variants_by_key[key]),
                    "track_ids": set(track_ids_by_key[key]),
                    "alias_canonical": alias_for_key.get(key),
                    "has_fuzzy_merge": False,
                    "min_score": 100.0,
                    "max_score": 100.0,
                }
            )

    clusters: list[ArtistCluster] = []
    resolution_map: dict[str, str] = {}

    for group in merged_groups:
        canonical = _pick_canonical_display(group["variants"], group["alias_canonical"])
        change_kinds: set[str] = set()
        if group["alias_canonical"]:
            change_kinds.add("alias_rule")
        if group["has_fuzzy_merge"]:
            change_kinds.add("fuzzy_match")

        for raw_name in group["variants"]:
            resolution_map[raw_name] = canonical
            if raw_name != canonical:
                for kind in classify_artist_change(raw_name, canonical):
                    change_kinds.add(kind)

        clusters.append(
            ArtistCluster(
                cluster_key=group["seed_key"],
                canonical_name=canonical,
                variants=dict(group["variants"]),
                max_fuzzy_score=round(group["max_score"], 1),
                min_fuzzy_score=round(group["min_score"], 1),
                matched_via_alias=bool(group["alias_canonical"]),
                has_fuzzy_merge=bool(group["has_fuzzy_merge"]),
                change_kinds=change_kinds,
                track_ids=sorted(group["track_ids"]),
            )
        )

    return clusters, resolution_map


def _detect_compilation(
    group_tracks: list[dict[str, Any]],
    resolution_map: dict[str, str],
) -> bool:
    """Detect Various Artists compilations cleanly without misclassifying solo albums with guests."""
    explicit_va = any(is_various_artists(t.get("album_artist")) for t in group_tracks)
    if explicit_va:
        return True

    primary_artists: Counter[str] = Counter()
    for t in group_tracks:
        raw_artist = t.get("artist") or t.get("album_artist") or ""
        if not raw_artist.strip():
            continue
        resolved = resolution_map.get(raw_artist) or normalize_artist_display(raw_artist)
        if resolved:
            primary_artists[resolved] += 1

    if len(primary_artists) >= 3:
        top_count = primary_artists.most_common(1)[0][1]
        total_attributed = sum(primary_artists.values())
        # If no single artist dominates (>= 60%), treat as compilation
        if total_attributed > 0 and (top_count / total_attributed) < 0.6:
            return True

    return False


def _pick_majority_year(tracks: list[dict[str, Any]]) -> Optional[int]:
    years = [int(t["year"]) for t in tracks if t.get("year")]
    if not years:
        return None
    counts = Counter(years)
    # Most frequent year; tie-break by earliest release year
    return sorted(counts.keys(), key=lambda y: (-counts[y], y))[0]


def _pick_canonical_album_title(tracks: list[dict[str, Any]]) -> str:
    titles: Counter[str] = Counter()
    for t in tracks:
        raw = t.get("album")
        if raw and str(raw).strip():
            cleaned = normalize_album_display(str(raw))
            # Strip trailing disc labels if multi-disc tracks are being consolidated
            stripped = cleaned
            if detect_disc_from_folder(t.get("folder_path", "")) is not None:
                stripped = clean_whitespace(
                    cleaned.replace("(Disc 1)", "")
                    .replace("(Disc 2)", "")
                    .replace("(CD 1)", "")
                    .replace("(CD 2)", "")
                ) or cleaned
            titles[stripped] += 1

    if titles:
        return sorted(titles.keys(), key=lambda s: (-titles[s], len(s), s.lower()))[0]
    folder = tracks[0].get("folder_path", "")
    return Path(get_album_base_folder(folder)).name or "Untitled Album"


def cluster_albums(
    tracks: list[dict[str, Any]],
    resolution_map: dict[str, str],
) -> list[AlbumCluster]:
    """
    Consolidate scattered tracks belonging to the same release by normalized album key,
    resolved Album Artist, and folder proximity (including multi-disc subfolders).
    """
    # Step 1: Group by (library_root, normalized_album_key) or base_folder when album tag missing
    raw_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for t in tracks:
        lib_root = str(t.get("library_root") or "jellyfin")
        alb_key = normalize_album_key(t.get("album"))
        if alb_key:
            raw_groups[(lib_root, f"alb::{alb_key}")].append(t)
        else:
            base_folder = get_album_base_folder(str(t.get("folder_path") or ""))
            raw_groups[(lib_root, f"dir::{base_folder}")].append(t)

    # Step 2: Within each normalized album title group, verify whether tracks share an artist
    # or belong to a compilation (splitting truly unrelated same-title albums by different artists
    # ONLY when they live in separate folders AND each has >= 3 tracks from a single distinct artist).
    final_groups: list[tuple[str, str, list[dict[str, Any]]]] = []
    for (lib_root, group_id), group_tracks in raw_groups.items():
        if group_id.startswith("dir::") or len(group_tracks) <= 2:
            final_groups.append((lib_root, group_id, group_tracks))
            continue

        # Bucket by base folder first to check for multi-artist compilation vs distinct same-name albums
        by_base_folder: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for t in group_tracks:
            by_base_folder[get_album_base_folder(str(t.get("folder_path") or ""))].append(t)

        if len(by_base_folder) == 1:
            final_groups.append((lib_root, group_id, group_tracks))
            continue

        # Check primary resolved artist per track across folders
        by_resolved_artist: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for t in group_tracks:
            raw_aa = t.get("album_artist") or t.get("artist") or ""
            resolved = resolution_map.get(raw_aa) or normalize_artist_display(raw_aa) or "Unknown Artist"
            by_resolved_artist[resolved].append(t)

        # If every folder is a full distinct album by a different artist (>= 3 tracks each), keep separate
        full_distinct_albums = (
            len(by_resolved_artist) > 1
            and all(len(sub) >= 3 for sub in by_resolved_artist.values())
            and all(
                len({get_album_base_folder(str(x.get("folder_path") or "")) for x in sub}) == 1
                for sub in by_resolved_artist.values()
            )
            and len({get_album_base_folder(str(x.get("folder_path") or "")) for x in group_tracks})
            == len(by_resolved_artist)
        )
        if full_distinct_albums:
            for artist_name, sub_tracks in by_resolved_artist.items():
                final_groups.append((lib_root, f"{group_id}::{normalize_artist_key(artist_name)}", sub_tracks))
        else:
            final_groups.append((lib_root, group_id, group_tracks))

    clusters: list[AlbumCluster] = []
    for lib_root, group_id, group_tracks in final_groups:
        is_comp = _detect_compilation(group_tracks, resolution_map)
        distinct_folders = sorted({str(t.get("folder_path") or "") for t in group_tracks})
        distinct_aa = sorted({(str(t.get("album_artist") or "").strip() or "(missing)") for t in group_tracks})

        # Determine multi-disc status from tags or subfolder naming
        disc_nums = set()
        for t in group_tracks:
            d = t.get("disc_no") or detect_disc_from_folder(str(t.get("folder_path") or ""))
            if d:
                disc_nums.add(int(d))
        is_multi_disc = len(disc_nums) > 1 or any(d > 1 for d in disc_nums)

        if is_comp:
            target_aa = "Various Artists"
        else:
            aa_votes: Counter[str] = Counter()
            for t in group_tracks:
                candidate_raw = t.get("album_artist") or t.get("artist") or ""
                if not str(candidate_raw).strip():
                    continue
                resolved = resolution_map.get(str(candidate_raw)) or normalize_artist_display(str(candidate_raw))
                if resolved:
                    # Slight weight bonus for existing clean Album Artist
                    weight = 2 if (t.get("album_artist") and not split_guest_credits(str(t["album_artist"])).was_split) else 1
                    aa_votes[resolved] += weight
            target_aa = aa_votes.most_common(1)[0][0] if aa_votes else "Unknown Artist"

        target_album = _pick_canonical_album_title(group_tracks)
        target_year = _pick_majority_year(group_tracks)

        # Sort tracks deterministically for disc/track normalization
        ordered_tracks = sorted(
            group_tracks,
            key=lambda t: (
                int(t.get("disc_no") or detect_disc_from_folder(str(t.get("folder_path") or "")) or 1),
                int(t.get("track_no") or 9999),
                str(t.get("path") or ""),
            ),
        )

        # Evaluate changes & provenance
        change_kinds: set[str] = set()
        provenance: list[str] = []

        if len(distinct_folders) > 1 and not (is_multi_disc and len({get_album_base_folder(f) for f in distinct_folders}) == 1):
            change_kinds.add("folder_consolidation")
            provenance.append(f"Consolidate {len(distinct_folders)} folders")

        if is_comp:
            change_kinds.add("compilation")
            provenance.append("Various Artists compilation")

        if is_multi_disc:
            provenance.append(f"Multi-disc ({max(disc_nums)} discs)")

        missing_aa_count = 0
        feat_split_count = 0
        year_fix_count = 0
        for t in ordered_tracks:
            raw_aa = t.get("album_artist")
            if not raw_aa or not str(raw_aa).strip():
                missing_aa_count += 1
                change_kinds.add("missing_album_artist")
            elif str(raw_aa) != target_aa:
                for ck in classify_artist_change(str(raw_aa), target_aa):
                    change_kinds.add(ck)
                    if ck == "feat_split":
                        feat_split_count += 1
            if target_year and t.get("year") != target_year:
                year_fix_count += 1
                change_kinds.add("year_uniformity")
            if t.get("album") and normalize_album_display(str(t["album"])) != target_album:
                change_kinds.add("album_title")

        if missing_aa_count > 0:
            provenance.append("Album Artist backfill")
        if feat_split_count > 0:
            provenance.append("feat. split")
        if year_fix_count > 0:
            provenance.append(f"Uniform year {target_year}")

        # Confidence heuristic
        confidence = 96.0
        if "folder_consolidation" in change_kinds:
            confidence = 91.0
        if "fuzzy_match" in change_kinds:
            confidence = min(confidence, 92.0)
        if is_comp:
            confidence = min(confidence, 90.0)
        if len(ordered_tracks) <= 2:
            confidence = min(confidence, 82.0)

        clusters.append(
            AlbumCluster(
                cluster_key=f"{lib_root}::{group_id}",
                library_root=lib_root,
                target_album_artist=target_aa,
                target_album=target_album,
                target_year=target_year,
                is_compilation=is_comp,
                is_multi_disc=is_multi_disc,
                distinct_folders=distinct_folders,
                distinct_album_artists=distinct_aa,
                tracks=ordered_tracks,
                provenance_chips=provenance,
                confidence_score=round(confidence, 1),
                change_kinds=change_kinds,
            )
        )

    return clusters
